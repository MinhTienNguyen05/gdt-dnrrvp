from urllib.parse import urlencode

from dnrrvp.files import atomic_json
from dnrrvp.items import DnrrvpItem
from dnrrvp.parsing import decode
from dnrrvp.reports import missing_reports, parse_report
from dnrrvp.spiders.businesses import DnrrSpider


class ReportRecoverySpider(DnrrSpider):
    name = "dnrrvp_reports"

    def next_catalog(self):
        # Preserve API checkpoints, page sizes, retry counts and completion.
        self.task_queue = iter(missing_reports(self.store))
        return self.advance() if self.session.get("code") else self.captcha_request()

    def advance(self):
        self.active = next(self.task_queue, None)
        self.renewals = 0
        return self.search() if self.active else None

    def search(self):
        params = {
            "idCqtCapTren": self.active["parent"],
            "idCqtQuanLy": self.active["child"],
            "mstNhaIn": "",
            "captchaCode": self.session["code"],
        }
        return self.request("/searchdnrrvp-report.html?" + urlencode(params), self.report_results)

    async def report_results(self, response):
        path = self.archive(response, "report-results")
        try:
            if not response.body.startswith(b"PK"):
                value = decode(response.text)
                if value.get("strMess"):
                    raise ValueError("captcha_rejected")
            records = parse_report(response.body)
        except ValueError as exc:
            reason = str(exc)
            if reason in ("captcha_rejected", "token_rejected") and self.renewals < 3:
                self.renewals += 1
                yield self.captcha_request()
                return
            records = []
            error = reason
        else:
            error = None
        item = DnrrvpItem(
            kind="report", task=dict(self.active), raw_path=path, data=records, error=error
        )
        yield item
        await item.persisted()
        self.save_session()
        atomic_json("reports/coverage.json", self.store.summary())
        request = self.advance()
        if request:
            yield request

    def failed(self, failure):
        # Network interruption must not replace the API task's source error.
        task = self.active
        self.active = None
        self.store.event("report_request_failed", {"task": task["id"] if task else None})
        return super().failed(failure)

    def closed(self, reason):
        self.close_reason = reason
        self.save_session()
        summary = self.store.summary()
        atomic_json("reports/coverage.json", summary)
        atomic_json(
            "reports/crawl-stats.json",
            {
                "reason": reason,
                "summary": summary,
                "scrapy_stats": self.crawler.stats.get_stats(),
                "mode": "reports",
            },
        )
        self.store.db.close()
