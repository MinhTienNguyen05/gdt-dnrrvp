"""Resume menu searches across persisted request budgets; stop for operator input."""

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from dnrrvp import locking as fcntl
from dnrrvp.files import atomic_json
from dnrrvp.portal.recovery import (
    recovery_progress,
    release_local_hourly_wait,
    requeue_detail_source_errors,
    requeue_transient_errors,
)
from dnrrvp.resilience import TRANSIENT_REASONS, restart_policy
from dnrrvp.storage import now


def launch_background(args):
    root = Path("data/portal_menu")
    root.mkdir(parents=True, exist_ok=True)
    logs = Path("data/logs")
    logs.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-B",
        "-m",
        "dnrrvp",
        "portal-run-all",
        "--date-from",
        args.date_from,
        "--date-to",
        args.date_to,
        "--requests-per-hour",
        str(args.requests_per_hour),
    ]
    if args.sections:
        command.extend(["--sections", args.sections])
    log_path = logs / "portal-supervisor.log"
    with log_path.open("a") as log:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            **(
                {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
                if os.name == "nt"
                else {"start_new_session": True}
            ),
        )
    for _ in range(50):
        if process.poll() is not None:
            raise RuntimeError("Background runner exited; inspect " + str(log_path))
        pid_file = root / "runner.pid"
        if pid_file.exists() and pid_file.read_text().strip() == str(process.pid):
            return {"status": "started", "pid": process.pid, "log": str(log_path)}
        time.sleep(0.1)
    return {"status": "starting", "pid": process.pid, "log": str(log_path)}


def run_portal(args):
    root = Path("data/portal_menu")
    root.mkdir(parents=True, exist_ok=True)
    Path("data/logs").mkdir(parents=True, exist_ok=True)
    status_file = root / "lookup_runner.json"
    with (root / "runner.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A portal runner is already active")
        (root / "runner.pid").write_text(str(os.getpid()))
        database = root / "lookups.sqlite3"
        if database.exists():
            with sqlite3.connect(database) as db:
                requeue_transient_errors(db)
                requeue_detail_source_errors(db)
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='traffic_state'").fetchone():
                    release_local_hourly_wait(db, args.requests_per_hour)
        while True:
            atomic_json(
                status_file,
                {
                    "updated_at": now(),
                    "status": "running",
                    "requests_per_hour": args.requests_per_hour,
                    "pid": os.getpid(),
                },
            )
            command = [
                sys.executable,
                "-B",
                "-m",
                "scrapy",
                "crawl",
                "gdt_portal_lookup",
                "-a",
                "captcha_mode=auto",
                "-a",
                "captcha_wait=0",
                "-a",
                "date_from=" + args.date_from,
                "-a",
                "date_to=" + args.date_to,
                "-s",
                "DN_MAX_REQUESTS=1200",
                "-s",
                "DN_REQUESTS_PER_HOUR=" + str(args.requests_per_hour),
                "-s",
                "DOWNLOAD_DELAY=" + str(max(1.0, 3600 / args.requests_per_hour)),
                "-s",
                "DN_BATCH_REST=5",
                "-s",
                "LOG_FILE=data/logs/portal-runner.log",
            ]
            if args.sections:
                command.extend(["-a", "sections=" + args.sections])
            coverage_path = root / "lookup_coverage.json"
            before = coverage_path.stat().st_mtime_ns if coverage_path.exists() else None
            result = subprocess.run(command, check=False)
            if not coverage_path.exists() or coverage_path.stat().st_mtime_ns == before:
                atomic_json(
                    status_file,
                    {
                        "updated_at": now(),
                        "status": "operator_required",
                        "reason": "worker_failed_before_checkpoint",
                        "return_code": result.returncode,
                    },
                )
                return
            coverage = json.loads(coverage_path.read_text())
            reason = coverage["reason"]
            stats_path = root / "lookup_stats.json"
            stats = (
                json.loads(stats_path.read_text()).get("stats", {}) if stats_path.exists() else {}
            )
            audit_path = root / "lookup_audit.json"
            audit_ok = (
                json.loads(audit_path.read_text()).get("passed", False)
                if audit_path.exists()
                else True
            )
            status = {
                "updated_at": now(),
                "reason": reason,
                "records": coverage["records"],
                "return_code": result.returncode,
            }
            transient = reason in TRANSIENT_REASONS
            policy = None
            if transient:
                restart_file = root / "lookup_restart.json"
                previous = json.loads(restart_file.read_text()) if restart_file.exists() else {}
                policy = restart_policy(
                    reason,
                    result.returncode,
                    stats.get("log_count/ERROR", 0),
                    recovery_progress(database),
                    previous,
                    time.time(),
                )
                atomic_json(restart_file, policy)
                status["consecutive_network_failures"] = policy["failures"]
            unexpected_errors = stats.get("log_count/ERROR", 0) > (
                stats.get("downloader/exception_count", 0) if transient else 0
            )
            if (
                result.returncode != 0
                or unexpected_errors
                or not audit_ok
                or (policy and policy["operator_required"])
                or (
                    not transient
                    and reason not in ("request_budget", "hourly_budget", "server_cooldown")
                )
            ):
                status["status"] = (
                    "finished_with_scope_limits"
                    if reason == "finished" and result.returncode == 0
                    else "operator_required"
                )
                if not audit_ok:
                    status.update(status="operator_required", reason="audit_failed")
                atomic_json(status_file, status)
                return
            until = policy["until"] if policy else 0
            if reason != "request_budget":
                if database.exists():
                    with sqlite3.connect(database) as db:
                        row = db.execute(
                            "SELECT until FROM traffic_state WHERE domain='tracuuhoadon.gdt.gov.vn'"
                        ).fetchone()
                        until = max(until, row[0] if row else 0)
                if until <= time.time():
                    until = time.time() + 30
            status.update(status="waiting" if until else "restarting", retry_after_epoch=until)
            atomic_json(status_file, status)
            while until > time.time():
                time.sleep(min(30, until - time.time()))
