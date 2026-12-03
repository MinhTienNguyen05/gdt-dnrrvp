"""Finish a crawl across rate-limit windows, without bypassing cooldowns."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from dnrrvp import locking as fcntl
from dnrrvp.files import atomic_json
from dnrrvp.resilience import TRANSIENT_REASONS, restart_policy
from dnrrvp.storage import Store, now


def worker_running():
    with open("data/crawl.lock", "a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(file, fcntl.LOCK_UN)
        return False


def decision(summary, reason, until, clock):
    if summary["complete"]:
        return "complete"
    if summary.get("complete_with_exceptions"):
        return "complete_with_exceptions"
    if reason in ("awaiting_manual_captcha", "captcha_rejected"):
        return "manual_input_required"
    if reason in ("access_denied",):
        return "operator_required"
    if reason not in (
        None,
        "hourly_budget",
        "request_budget",
        "server_cooldown",
        "page_budget",
        "unit_retries_pending",
        *TRANSIENT_REASONS,
    ):
        return "operator_required"
    if until > clock:
        return "cooldown"
    return "resume"


def run_all(args):
    Path("data/logs").mkdir(parents=True, exist_ok=True)
    lock = open("data/supervisor.lock", "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("A crawl supervisor is already running")
    process = None
    observed_running = worker_running()
    batches = 0
    process_started_at = 0
    handled_exit = None
    last_reason = None
    restart_file = Path("data/restart-state.json")
    restart_state = json.loads(restart_file.read_text()) if restart_file.exists() else {}
    try:
        while True:
            store = Store()
            summary = store.summary()
            from dnrrvp.reports import missing_reports

            report_phase = bool(getattr(args, "reports_first", False) and missing_reports(store))
            recovery_phase = bool(getattr(args, "repair_incomplete", False)) and not report_phase
            tax_phase = bool(getattr(args, "tax_hints", None)) and not report_phase
            if process is not None and process.poll() is None or worker_running():
                state = "running"
                observed_running = True
                until = 0
            else:
                reason = None
                stats = Path("reports/crawl-stats.json")
                if observed_running and stats.exists():
                    previous = json.loads(stats.read_text())
                    reason = previous["reason"]
                    reports_finished = reason == "finished" and previous.get("mode") == "reports"
                    if reports_finished:
                        reason = None
                    last_reason = reason
                    stale = bool(process is not None and stats.stat().st_mtime < process_started_at)
                    if stale:
                        reason = "worker_failed_without_report"
                    identity = (stats.stat().st_mtime, process.pid if process else None)
                    if identity != handled_exit:
                        if reports_finished:
                            from dnrrvp.operations import audit, export

                            validation = audit(store)
                            atomic_json("reports/audit.json", validation)
                            if not validation["passed"]:
                                raise SystemExit("Report recovery audit failed")
                            export(store)
                        restart_state = restart_policy(
                            reason,
                            process.poll() if process else None,
                            previous.get("scrapy_stats", {}).get("log_count/ERROR", 0),
                            summary["records"] + summary.get("report_records", 0),
                            restart_state,
                            time.time(),
                        )
                        atomic_json(restart_file, restart_state)
                        handled_exit = identity
                    if restart_state["operator_required"]:
                        reason = "operator_required"
                elif process is not None and process.poll() not in (None, 0, 3):
                    reason = "operator_required"
                try:
                    until = store.db.execute(
                        "SELECT COALESCE(MAX(until),0) FROM traffic_state"
                    ).fetchone()[0]
                except Exception:
                    until = 0
                until = max(until, restart_state.get("until", 0))
                if not report_phase and not store.tasks() and summary.get("next_unit_retry_at"):
                    until = max(until, summary["next_unit_retry_at"])
                state = decision(summary, reason, until, time.time())
            atomic_json(
                "reports/supervisor.json",
                {
                    "updated_at": now(),
                    "pid": os.getpid(),
                    "worker_pid": process.pid if process and process.poll() is None else None,
                    "state": state,
                    "last_worker_reason": last_reason,
                    "network_failures": restart_state.get("failures", 0),
                    "mode": "reports"
                    if report_phase
                    else "tax_filter"
                    if tax_phase
                    else "recovery"
                    if recovery_phase
                    else "api",
                    "retry_after_epoch": until,
                    "batches_started": batches,
                    "summary": summary,
                },
            )
            store.db.close()
            if state in ("complete", "complete_with_exceptions"):
                from dnrrvp.operations import audit, export

                store = Store()
                validation = audit(store)
                atomic_json("reports/audit.json", validation)
                if not validation["passed"]:
                    raise SystemExit(2)
                export(store)
                store.db.close()
                return
            if state in ("manual_input_required", "operator_required"):
                print("Supervisor paused:", state, flush=True)
                raise SystemExit(3 if state == "manual_input_required" else 2)
            if state == "resume":
                operation = (
                    "recover-reports"
                    if report_phase
                    else "recover-tax"
                    if tax_phase
                    else "recover-api"
                    if recovery_phase
                    else "crawl"
                )
                command = [
                    sys.executable,
                    "-m",
                    "dnrrvp",
                    operation,
                    "--rows",
                    str(args.rows),
                    "--captcha-mode",
                    args.captcha_mode,
                    "--captcha-length",
                    str(args.captcha_length),
                    "--captcha-wait",
                    str(args.captcha_wait),
                    "--max-requests",
                    str(args.max_requests),
                    "--requests-per-hour",
                    str(args.requests_per_hour),
                ]
                if tax_phase:
                    command += ["--tax-hints", args.tax_hints]
                process_started_at = time.time()
                process = subprocess.Popen(command)
                batches += 1
                observed_running = True
                atomic_json(
                    "reports/supervisor.json",
                    {
                        "updated_at": now(),
                        "pid": os.getpid(),
                        "worker_pid": process.pid,
                        "state": "starting",
                        "retry_after_epoch": 0,
                        "batches_started": batches,
                        "summary": summary,
                    },
                )
            time.sleep(30)
    except KeyboardInterrupt:
        if process is not None and process.poll() is None:
            process.send_signal(2)
        raise
    finally:
        lock.close()
