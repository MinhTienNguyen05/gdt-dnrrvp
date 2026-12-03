import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from dnrrvp import locking as fcntl
from dnrrvp.files import atomic_json
from dnrrvp.portal.constants import DEFAULT_REQUESTS_PER_HOUR
from dnrrvp.storage import Store


def main():
    parser = argparse.ArgumentParser(
        description="Scrapy crawler for GDT risky/violating businesses"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    coverage = sub.add_parser(
        "coverage", help="Report menu groups and declared/observed field coverage"
    )
    coverage.add_argument("--output", help="Report path prefix, without file extension")
    portal = sub.add_parser(
        "portal-run-all", help="Resume the other menu searches using known tax IDs"
    )
    portal.add_argument("--sections")
    portal.add_argument("--date-from", default="01/01/1990")
    portal.add_argument("--date-to", required=True)
    portal.add_argument("--requests-per-hour", type=int, default=DEFAULT_REQUESTS_PER_HOUR)
    portal.add_argument(
        "--detach", action="store_true", help="Run in a separate background session"
    )
    crawl = sub.add_parser("crawl")
    crawl.add_argument("--rows", type=int, choices=range(15, 51), default=50)
    crawl.add_argument("--captcha-mode", choices=["auto", "manual"], default="auto")
    crawl.add_argument("--captcha-wait", type=int, default=900)
    crawl.add_argument("--captcha-length", type=int, default=6)
    crawl.add_argument("--parent")
    crawl.add_argument("--max-pages", type=int, default=0)
    crawl.add_argument("--max-requests", type=int, default=0)
    crawl.add_argument("--requests-per-hour", type=int, default=1200)
    crawl.add_argument(
        "--reports-first",
        action="store_true",
        help="Recover missing Excel reports before retrying API gaps",
    )
    crawl.add_argument(
        "--repair-incomplete",
        action="store_true",
        help="Recover full JSON with alternate windows and reconcile against Excel",
    )
    crawl.add_argument(
        "--tax-hints", help="JSON lookup hints; final records must come from the official API"
    )
    sub.add_parser("recover-reports", parents=[crawl], add_help=False)
    sub.add_parser("recover-api", parents=[crawl], add_help=False)
    sub.add_parser("recover-tax", parents=[crawl], add_help=False)
    sub.add_parser(
        "run-all",
        parents=[crawl],
        add_help=False,
        help="Continue across hourly cooldowns until the source is complete or needs operator input",
    )
    unavailable = sub.add_parser(
        "mark-unavailable",
        help="Record blocked units as source_unavailable (explicit exception, not complete)",
    )
    unavailable.add_argument("--unit", action="append", required=True, help="Unit id, repeatable")
    unavailable.add_argument("--reason", required=True, help="Evidence/justification")
    for command in ("report", "audit", "export", "retry-failed", "retry-cache-windows"):
        sub.add_parser(command)
    args = parser.parse_args()
    if args.command == "coverage":
        from dnrrvp.portal.coverage import write_coverage

        print(json.dumps(write_coverage(output=args.output), ensure_ascii=False))
        return
    if args.command == "portal-run-all":
        if args.requests_per_hour < 1:
            parser.error("requests-per-hour must be positive")
        from dnrrvp.portal_runner import run_portal

        if args.detach:
            from dnrrvp.portal_runner import launch_background

            print(json.dumps(launch_background(args), ensure_ascii=False))
            return
        run_portal(args)
        return
    if args.command in ("crawl", "run-all", "recover-reports", "recover-api", "recover-tax"):
        if (
            min(args.max_pages, args.max_requests, args.captcha_wait) < 0
            or args.requests_per_hour < 1
        ):
            parser.error("Invalid request/page/wait limits")
    if args.command == "run-all":
        if args.parent or args.max_pages:
            parser.error("run-all must cover every unit; use crawl for filtered/page-limited runs")
        from dnrrvp.runner import run_all

        run_all(args)
        return
    if args.command in ("crawl", "recover-reports", "recover-api", "recover-tax"):
        if (
            min(args.max_pages, args.max_requests, args.captcha_wait) < 0
            or args.requests_per_hour < 1
        ):
            parser.error("Invalid request/page/wait limits")
        Path("data/logs").mkdir(parents=True, exist_ok=True)
        from scrapy.crawler import CrawlerProcess
        from scrapy.settings import Settings

        from dnrrvp.spiders.businesses import DnrrSpider

        if args.command == "recover-reports":
            from dnrrvp.spiders.reports import ReportRecoverySpider

            DnrrSpider = ReportRecoverySpider
        if args.command == "recover-api":
            from dnrrvp.spiders.recovery import ApiRecoverySpider

            DnrrSpider = ApiRecoverySpider
        if args.command == "recover-tax":
            if not args.tax_hints:
                parser.error("recover-tax requires --tax-hints")
            from dnrrvp.spiders.tax_recovery import TaxRecoverySpider

            DnrrSpider = TaxRecoverySpider
        settings = Settings()
        settings.setmodule("dnrrvp.settings")
        settings.set("DN_MAX_REQUESTS", args.max_requests)
        settings.set("DN_REQUESTS_PER_HOUR", args.requests_per_hour)
        log = Path("data/logs") / f"crawl-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.log"
        settings.set("LOG_FILE", str(log))
        print("Scrapy log:", log, flush=True)
        runner = CrawlerProcess(settings)
        crawler = runner.create_crawler(DnrrSpider)
        runner.crawl(
            crawler,
            rows=args.rows,
            captcha_mode=args.captcha_mode,
            captcha_wait=args.captcha_wait,
            captcha_length=args.captcha_length,
            parent=args.parent,
            max_pages=args.max_pages,
            **({"tax_hints": args.tax_hints} if args.command == "recover-tax" else {}),
        )
        runner.start()
        reason = getattr(crawler.spider, "close_reason", None)
        stats = crawler.stats.get_stats()
        if reason != "finished" or stats.get("log_count/ERROR", 0):
            raise SystemExit(
                3
                if reason
                in (
                    "awaiting_manual_captcha",
                    "page_budget",
                    "hourly_budget",
                    "request_budget",
                    "server_cooldown",
                    "unit_retries_pending",
                    "network_retry",
                )
                else 2
            )
    else:
        store = Store()
        if args.command == "retry-cache-windows":
            from dnrrvp.recovery import requeue_cached_windows

            with (
                open("data/crawl.lock", "a") as worker,
                open("data/supervisor.lock", "a") as supervisor,
            ):
                for lock in (worker, supervisor):
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        parser.error(
                            "Stop worker and supervisor before requeueing recovery windows"
                        )
                count = requeue_cached_windows(store)
            print(
                json.dumps(
                    {"requeued_windows": count, "preserved_records": store.summary()["records"]}
                )
            )
            store.db.close()
            return
        if args.command == "mark-unavailable":
            with open("data/crawl.lock", "a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    parser.error("Stop the worker before marking units unavailable")
                try:
                    marked = store.mark_source_unavailable(args.unit, args.reason)
                except ValueError as exc:
                    parser.error(str(exc))
            print(json.dumps({"marked": marked}, ensure_ascii=False, indent=2))
            atomic_json("reports/coverage.json", store.summary())
            store.db.close()
            return
        if args.command == "retry-failed":
            with open("data/crawl.lock", "a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    parser.error("Stop the worker before explicitly requeueing failed units")
                count = store.requeue_failed()
            print(
                json.dumps(
                    {"requeued_units": count, "preserved_records": store.summary()["records"]}
                )
            )
            store.db.close()
            return
        if args.command == "audit":
            from dnrrvp.operations import audit

            report = audit(store)
            atomic_json("reports/audit.json", report)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            if not report["passed"]:
                raise SystemExit(2)
        if args.command == "export":
            from dnrrvp.operations import export

            export(store)
        report = store.summary()
        atomic_json("reports/coverage.json", report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        store.db.close()


if __name__ == "__main__":
    main()
