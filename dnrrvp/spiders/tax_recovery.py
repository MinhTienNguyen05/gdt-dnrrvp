import json
import re
from pathlib import Path
from urllib.parse import parse_qs

import scrapy

from dnrrvp.items import DnrrvpItem
from dnrrvp.parsing import source_error_page
from dnrrvp.recovery import reconcile
from dnrrvp.spiders.businesses import DnrrSpider


class TaxRecoverySpider(DnrrSpider):
    name = "dnrrvp_tax_recovery"

    def __init__(self, tax_hints=None, **kwargs):
        super().__init__(**kwargs)
        hints = json.loads(Path(tax_hints).read_text()) if tax_hints else []
        if not isinstance(hints, list):
            raise ValueError("tax_hints_must_be_list")
        unique = {}
        for hint in hints:
            hint = {**hint, "page": int(hint.get("page", 1)), "rows": int(hint.get("rows", 50))}
            if (
                not re.fullmatch(r"\d{10}(?:-?\d{3})?", hint.get("tax_id", ""))
                or hint["page"] < 1
                or not 1 <= hint["rows"] <= 50
                or not self.store.db.execute(
                    "SELECT 1 FROM tasks WHERE id=?", (hint.get("task_id"),)
                ).fetchone()
            ):
                raise ValueError("invalid_tax_hint")
            unique[(hint["task_id"], hint["tax_id"], hint["page"], hint["rows"])] = hint
        self.hints = list(unique.values())

    def next_catalog(self):
        self.task_queue = iter(self.hints)
        return self.advance() if self.session.get("code") else self.captcha_request()

    def advance(self):
        for hint in self.task_queue:
            task = dict(
                self.store.db.execute(
                    "SELECT * FROM tasks WHERE id=?", (hint["task_id"],)
                ).fetchone()
            )
            if task["status"] in ("complete", "reconciled", "source_unavailable"):
                continue
            if self.store.db.execute(
                "SELECT 1 FROM recovery_queries WHERE task_id=? AND tax_hint=? AND page=? AND rows=?",
                (task["id"], hint["tax_id"], hint["page"], hint["rows"]),
            ).fetchone():
                continue
            self.active = task
            self.hint = hint
            self.renewals = 0
            self.active.update(next_page=hint["page"], rows=hint["rows"])
            return self.search()
        self.active = None
        return None

    def search(self):
        request = super().search()
        params = {
            k: v[0] for k, v in parse_qs(request.body.decode(), keep_blank_values=True).items()
        }
        params["mstNhaIn"] = self.hint["tax_id"]
        return scrapy.FormRequest(
            request.url,
            formdata=params,
            callback=self.search_results,
            errback=self.failed,
            dont_filter=True,
            headers=request.headers,
        )

    async def search_results(self, response):
        self.busy = False
        path = self.archive(response, "api-tax-recovery")
        tax_id = self.hint["tax_id"]
        try:
            if source_error_page(response.body):
                raise ValueError("source_error_html")
            item = DnrrvpItem(
                kind="window",
                task=dict(self.active),
                page=self.active["next_page"],
                rows=self.active["rows"],
                raw_path=path,
                tax_hint=tax_id,
            )
            yield item
            await item.persisted()
        except ValueError as exc:
            reason = str(exc)
            if reason in ("captcha_rejected", "token_rejected") and self.renewals < 3:
                self.renewals += 1
                self.pending = "reauth"
                yield self.refresh()
                return
            item = DnrrvpItem(
                kind="window",
                task=dict(self.active),
                page=self.active["next_page"],
                rows=self.active["rows"],
                raw_path=path,
                error=reason,
                tax_hint=tax_id,
            )
            yield item
            await item.persisted()
        self.store.event(
            "tax_hint_used",
            {
                "task": self.active["id"],
                "tax_id_hint": tax_id,
                "hint_source": self.hint.get("source"),
                "raw": path,
            },
        )
        reconcile(self.store, self.active["id"])
        self.session["token_inflight"] = False
        self.save_session()
        self.pending = "next"
        yield self.refresh()

    def failed(self, failure):
        self.active = None
        return super().failed(failure)

    def closed(self, reason):
        self.active = None
        summary = self.store.summary()
        if reason == "finished" and not (
            summary["complete"] or summary["complete_with_exceptions"]
        ):
            reason = "unit_failures_remaining"
        super().closed(reason)
