"""Persisted rate budgets and server-directed cooldown, without IP rotation."""

import asyncio
import math
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

from scrapy.exceptions import IgnoreRequest

from dnrrvp.files import atomic_json
from dnrrvp.resilience import classify_failure


class TrafficStop(IgnoreRequest):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def retry_after(value, clock=time.time):
    if not value:
        return 0
    try:
        seconds = float(value)
        return max(0, seconds) if math.isfinite(seconds) else 0
    except (ValueError, TypeError):
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - clock())
        except (ValueError, TypeError, OverflowError):
            return 0


class TrafficMiddleware:
    def __init__(self, crawler):
        self.crawler = crawler
        self.limit = crawler.settings.getint("DN_REQUESTS_PER_HOUR", 1200)
        self.run_limit = crawler.settings.getint("DN_MAX_REQUESTS", 2000)
        self.break_after = crawler.settings.getint("DN_FAILURE_LIMIT", 3)
        self.batch = crawler.settings.getint("DN_BATCH_SIZE", 100)
        self.rest = crawler.settings.getfloat("DN_BATCH_REST", 30)
        self.count = 0
        self.lock = asyncio.Lock()
        self.initialized = False

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    def setup(self):
        db = self.crawler.spider.store.db
        if not self.initialized:
            db.executescript("""CREATE TABLE IF NOT EXISTS traffic_state
              (domain TEXT PRIMARY KEY, until REAL DEFAULT 0, failures INTEGER DEFAULT 0);
              CREATE TABLE IF NOT EXISTS traffic_requests(domain TEXT,ts REAL);
              CREATE INDEX IF NOT EXISTS traffic_time ON traffic_requests(domain,ts);""")
            self.initialized = True
        return db

    def stop(self, reason, until=0):
        self.crawler.stats.set_value("hct/stop_reason", reason)
        atomic_json("reports/traffic-stop.json", {"reason": reason, "retry_after_epoch": until})
        self.crawler.spider.store.event(
            "traffic_stop", {"reason": reason, "retry_after_epoch": until}
        )
        raise TrafficStop(reason)

    async def process_request(self, request):
        async with self.lock:
            db = self.setup()
            domain = urlparse(request.url).netloc
            now = time.time()
            with db:
                db.execute("DELETE FROM traffic_requests WHERE ts<?", (now - 3600,))
                db.execute("INSERT OR IGNORE INTO traffic_state(domain) VALUES(?)", (domain,))
            until = db.execute(
                "SELECT until FROM traffic_state WHERE domain=?", (domain,)
            ).fetchone()[0]
            if until > now:
                # Persist and exit for long cooldowns rather than tying up a worker.
                if until - now > 60:
                    self.stop("server_cooldown", until)
                await asyncio.sleep(until - now)
            if self.run_limit and self.count >= self.run_limit:
                self.stop("request_budget")
            if self.batch and self.count and self.count % self.batch == 0:
                await asyncio.sleep(self.rest)
            now = time.time()
            recent = db.execute(
                "SELECT COUNT(*),MIN(ts) FROM traffic_requests WHERE domain=? AND ts>?",
                (domain, now - 3600),
            ).fetchone()
            if self.limit and recent[0] >= self.limit:
                until = recent[1] + 3600
                with db:
                    db.execute("UPDATE traffic_state SET until=? WHERE domain=?", (until, domain))
                self.stop("hourly_budget", until)
            with db:
                db.execute("INSERT INTO traffic_requests VALUES(?,?)", (domain, time.time()))
            self.count += 1

    def process_response(self, request, response):
        db = self.setup()
        domain = urlparse(request.url).netloc
        body = response.body[:4096].lower()
        blocked = response.status in (401, 403) or b"request rejected" in body
        transient = response.status in (408, 429, 500, 502, 503, 504, 522, 524)
        if blocked or transient:
            failures = (
                db.execute(
                    "SELECT failures FROM traffic_state WHERE domain=?", (domain,)
                ).fetchone()[0]
                + 1
            )
            wait = max(
                retry_after(response.headers.get("Retry-After", b"").decode()),
                900 if blocked else min(30 * 2 ** min(failures - 1, 8), 3600),
            )
            until = time.time() + wait
            with db:
                db.execute(
                    "UPDATE traffic_state SET until=?,failures=? WHERE domain=?",
                    (until, failures, domain),
                )
            # POST retry must pass through token recovery in a fresh worker.
            self.stop("access_denied" if blocked else "server_cooldown", until)
        else:
            with db:
                db.execute("UPDATE traffic_state SET failures=0 WHERE domain=?", (domain,))
        return response

    def process_exception(self, request, exception):
        if isinstance(exception, TrafficStop):
            return None
        if not classify_failure(exception)["transient"]:
            return None
        db = self.setup()
        domain = urlparse(request.url).netloc
        row = db.execute("SELECT failures FROM traffic_state WHERE domain=?", (domain,)).fetchone()
        if row is None:
            return None
        failures = row[0] + 1
        wait = min(30 * 2 ** min(failures - 1, 8), 3600)
        until = time.time() + wait
        with db:
            db.execute(
                "UPDATE traffic_state SET until=?,failures=? WHERE domain=?",
                (until, failures, domain),
            )
        if failures >= self.break_after or wait > 60:
            self.stop("server_cooldown", until)
        return None
