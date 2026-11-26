from collections import deque

from scrapy.exceptions import CloseSpider

from dnrrvp.files import atomic_json
from dnrrvp.items import DnrrvpItem
from dnrrvp.parsing import decode, source_error_page
from dnrrvp.recovery import next_window, parse_window, reconcile
from dnrrvp.spiders.businesses import DnrrSpider


class ApiRecoverySpider(DnrrSpider):
    name = "dnrrvp_api_recovery"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.last_window = None
        self.primer_target = None
        self.is_priming = False

    def next_catalog(self):
        self.task_queue = deque(
            [
                dict(r)
                for r in self.store.db.execute("""SELECT t.* FROM tasks t
            JOIN report_results r ON r.task_id=t.id WHERE t.status NOT IN ('complete','reconciled','source_unavailable')
            AND r.status='saved' ORDER BY t.parent,t.child""")
            ]
        )
        return self.advance() if self.session.get("code") else self.captcha_request()

    def advance(self):
        while self.task_queue:
            task = self.task_queue.popleft()
            if reconcile(self.store, task["id"]):
                continue
            self.active = task
            self.renewals = 0
            self.unit_requests = 0
            self.last_window = None
            self.primer_target = None
            self.is_priming = False
            request = self.next_recovery_window()
            if request:
                return request
        self.active = None
        return None

    def next_recovery_window(self):
        if reconcile(self.store, self.active["id"]):
            return None
        forced = self.primer_target
        self.primer_target = None
        window = forced or next_window(self.store, self.active["id"])
        if window is None:
            self.store.event("api_recovery_exhausted", {"task": self.active["id"]})
            return None
        if self.unit_requests >= 20:
            self.task_queue.append(self.active)
            self.store.event(
                "api_recovery_rotated", {"task": self.active["id"], "requests": self.unit_requests}
            )
            return None
        prime = not forced and (
            (self.last_window is None and window[0] != 1)
            or (
                self.last_window
                and window[0] == self.last_window[0]
                and window[1] != self.last_window[1]
            )
        )
        if prime:
            self.primer_target = window
            window = (1 if window[0] != 1 else 2, window[1])
            self.is_priming = True
        self.active["next_page"], self.active["rows"] = window
        return self.search()

    async def search_results(self, response):
        self.busy = False
        self.unit_requests += 1
        path = self.archive(response, "api-recovery")
        existing = self.store.db.execute(
            "SELECT 1 FROM recovery_queries WHERE task_id=? AND page=? AND rows=?",
            (self.active["id"], self.active["next_page"], self.active["rows"]),
        ).fetchone()
        try:
            if source_error_page(response.body):
                raise ValueError("source_error_html")
            if self.is_priming and existing:
                parse_window(
                    response.text, self.active, self.active["next_page"], self.active["rows"]
                )
                self.store.event("api_recovery_primed", {"task": self.active["id"], "raw": path})
            else:
                item = DnrrvpItem(
                    kind="window",
                    task=dict(self.active),
                    page=self.active["next_page"],
                    rows=self.active["rows"],
                    raw_path=path,
                )
                yield item
                await item.persisted()
        except ValueError as exc:
            reason = str(exc)
            if reason in ("token_rejected", "captcha_rejected") and self.renewals < 3:
                self.renewals += 1
                self.pending = "reauth"
                yield self.refresh()
                return
            if not existing:
                item = DnrrvpItem(
                    kind="window",
                    task=dict(self.active),
                    page=self.active["next_page"],
                    rows=self.active["rows"],
                    raw_path=path,
                    error=reason,
                )
                yield item
                await item.persisted()
            else:
                self.store.event(
                    "api_recovery_prime_failed",
                    {"task": self.active["id"], "reason": reason, "raw": path},
                )
        self.last_window = (self.active["next_page"], self.active["rows"])
        self.is_priming = False
        self.session["token_inflight"] = False
        self.save_session()
        self.pending = "recovery_next"
        yield self.refresh()

    def refreshed(self, response):
        if self.pending != "recovery_next":
            yield from super().refreshed(response)
            return
        self.archive(response, "token-refresh")
        try:
            token = decode(response.text).get("newToken")
            if not isinstance(token, str) or not token:
                raise ValueError("token_refresh_missing")
        except ValueError:
            if self.refresh_recovery:
                raise CloseSpider("token_refresh_failed")
            self.refresh_recovery = True
            yield self.request("/dnrrvp.html", self.home)
            return
        self.refresh_recovery = False
        self.session.update(token=token, token_inflight=False)
        self.save_session()
        request = self.next_recovery_window() or self.advance()
        atomic_json("reports/coverage.json", self.store.summary())
        if request:
            yield request

    def failed(self, failure):
        self.active = None
        return super().failed(failure)

    def closed(self, reason):
        self.active = None
        # Never mutate a task's original pagination after recovery requests.
        summary = self.store.summary()
        if reason == "finished" and not (
            summary["complete"] or summary["complete_with_exceptions"]
        ):
            reason = "unit_failures_remaining"
        super().closed(reason)
