"""Search the other public grids using known tax IDs and office catalogs."""

import hashlib
import http.cookiejar
import json
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import scrapy
from scrapy.exceptions import CloseSpider

from dnrrvp.files import atomic_json
from dnrrvp.items import DnrrvpItem
from dnrrvp.parsing import decode, source_error_page
from dnrrvp.portal import SECTIONS, PortalJobs, parse_grid, verify_scope
from dnrrvp.portal.constants import (
    DEFAULT_ROWS,
    EXPORT_EVERY_PAGES,
    EXPORT_EVERY_READS,
    READ_CONCURRENCY,
)
from dnrrvp.portal.planning import plan_jobs
from dnrrvp.resilience import TRANSIENT_REASONS, classify_failure
from dnrrvp.spiders.businesses import BASE, COOKIE_FIELDS, DnrrSpider
from dnrrvp.spiders.portal_menu import table_data
from dnrrvp.storage import now


class PortalLookupSpider(DnrrSpider):
    name = "gdt_portal_lookup"
    custom_settings = {
        "CONCURRENT_REQUESTS": READ_CONCURRENCY,
        "CONCURRENT_REQUESTS_PER_DOMAIN": READ_CONCURRENCY,
        "AUTOTHROTTLE_TARGET_CONCURRENCY": READ_CONCURRENCY,
        "AUTOTHROTTLE_MAX_DELAY": 15,
    }

    def __init__(
        self,
        source_db="data/dnrrvp.sqlite3",
        output="data/portal_menu",
        sections=None,
        date_from="01/01/1990",
        date_to=None,
        retry_errors="false",
        **kwargs,
    ):
        kwargs.setdefault("rows", DEFAULT_ROWS)
        super().__init__(db=str(Path(output) / "lookups.sqlite3"), **kwargs)
        if self.rows != DEFAULT_ROWS:
            raise ValueError("portal pagination uses a fixed 20 rows for resumability")
        self.output = Path(output)
        self.jobs = PortalJobs(self.store, output)
        self.session_file = self.output / "lookup_session.json"
        self.selected = sections.split(",") if sections else list(SECTIONS)
        if any(s not in SECTIONS for s in self.selected):
            raise ValueError("unknown_portal_section")
        self.date_from = date_from
        # Client's local date; do not infer it from a server's clock.
        self.date_to = date_to or datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%d/%m/%Y")
        if datetime.strptime(date_from, "%d/%m/%Y") > datetime.strptime(self.date_to, "%d/%m/%Y"):
            raise ValueError("invalid_date_bounds")
        self.source_db = source_db
        self.seed()
        if str(retry_errors).lower() == "true":
            with self.store.db:
                self.store.db.execute(
                    "UPDATE portal_jobs SET status='pending' WHERE status='error' AND attempts<3"
                )
        self.empty_witness = None
        self.current_detail = None
        self.current_nested = None
        self.code_verified = False
        self.read_inflight = set()
        self.read_stopping = False
        self.reads_done = 0

    def seed(self):
        plan_jobs(self.jobs, self.source_db, self.selected, self.date_from, self.date_to)

    async def start(self):
        self.jobs.discover_grids()
        if self.session_file.exists():
            self.session = json.loads(self.session_file.read_text())
            for attrs in self.session.get("cookies", []):
                self.jar().set_cookie(
                    http.cookiejar.Cookie(**{k: v for k, v in attrs.items() if k in COOKIE_FIELDS})
                )
        request = self.advance()
        if request:
            yield request

    def advance(self):
        if self.read_inflight or self.read_stopping:
            return None
        self.active = None
        self.empty_witness = None
        self.renewals = 0
        if self.max_pages and self.pages_done >= self.max_pages:
            raise CloseSpider("page_budget")
        detail = self.next_detail()
        if detail:
            return detail
        nested = self.next_nested()
        if nested:
            return nested
        probed = {
            r[0]
            for r in self.store.db.execute(
                "SELECT j.section FROM portal_pages p JOIN portal_jobs j ON j.id=p.job UNION SELECT j.section FROM portal_attempts a JOIN portal_jobs j ON j.id=a.job"
            )
        }
        fresh = [s for s in self.selected if s not in probed]
        candidates = fresh or self.selected
        marks = ",".join("?" for _ in candidates)
        row = self.store.db.execute(
            f"SELECT * FROM portal_jobs WHERE status='pending' AND section IN ({marks}) ORDER BY priority DESC,seq LIMIT 1",
            candidates,
        ).fetchone()
        if row is None and fresh:
            marks = ",".join("?" for _ in self.selected)
            row = self.store.db.execute(
                f"SELECT * FROM portal_jobs WHERE status='pending' AND section IN ({marks}) ORDER BY priority DESC,seq LIMIT 1",
                self.selected,
            ).fetchone()
        if row:
            self.active = dict(row)
            return self.request("/" + row["section"] + ".html", self.home)
        return None

    def home(self, response):
        self.archive(response, "lookup-form")
        name = response.css('input[name="struts.token.name"]::attr(value)').get()
        token = response.xpath("//input[@name=$name]/@value", name=name or "").get()
        if not name or not token:
            self.jobs.error(self.active, "home_token_missing", response.body)
            return self.advance()
        stale_token = self.session.get("token_inflight") and self.session.get("token") == token
        self.session.update(token_name=name, token=token, token_inflight=bool(stale_token))
        self.session.setdefault("epoch", uuid.uuid4().hex)
        self.save_session()
        if stale_token:
            self.pending = "form_auth"
            return self.refresh()
        return self.form_ready()

    def form_ready(self):
        if not self.session.get("code"):
            return self.captcha_request()
        return self.search() if self.code_verified else self.validate_code()

    def captcha_request(self):
        self.code_verified = False
        return super().captcha_request()

    def code_validated(self, response):
        value = decode(response.text)
        self.code_verified = not bool(value.get("strMess"))
        if self.code_verified and any(
            value.get(k) for k in ("actionErrors", "errorMessages", "fieldErrors", "errors")
        ):
            self.code_verified = False
            raise CloseSpider("captcha_validation_error")
        yield from super().code_validated(response)

    def archive(self, response, label):
        return self.jobs.archive(response.body)[0]

    def search(self):
        self.busy = True
        self.session["token_inflight"] = True
        self.save_session()
        params = json.loads(self.active["params"])
        params.update(
            {
                "captchaCode": self.session["code"],
                "struts.token.name": self.session["token_name"],
                self.session["token_name"]: self.session["token"],
                "page": str(self.active["next_page"]),
                "rows": str(self.rows),
                "sidx": "",
                "sord": "asc",
                "_search": "false",
            }
        )
        return scrapy.FormRequest(
            BASE + "/" + SECTIONS[self.active["section"]],
            formdata=params,
            callback=self.search_results,
            errback=self.failed,
            dont_filter=True,
            headers={
                "Referer": BASE + "/" + self.active["section"] + ".html",
                "X-Requested-With": "XMLHttpRequest",
            },
        )

    async def search_results(self, response):
        self.busy = False
        try:
            value, items = parse_grid(response.body, self.active["next_page"], self.rows)
            verify_scope(value, json.loads(self.active["params"]))
            if not items and self.empty_witness is None:
                self.empty_witness = self.jobs.archive(response.body)[0]
                self.pending = "empty_check"
                yield self.refresh()
                return
            item = DnrrvpItem(
                kind="portal",
                task=dict(self.active),
                rows=self.rows,
                raw_path=self.jobs.archive(response.body)[0],
                data={
                    kind: {
                        "path": path,
                        "sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                    }
                    for kind, path in (
                        ("witness", self.empty_witness),
                        ("authentication", self.last_validation_path),
                    )
                }
                if not items
                else None,
            )
            yield item
            await item.persisted()
            self.pages_done += 1
        except ValueError as exc:
            reason = str(exc)
            if reason in ("captcha_rejected", "token_rejected") and self.renewals < 2:
                self.code_verified = False
                self.renewals += 1
                self.pending = "reauth"
                yield self.refresh()
                return
            self.jobs.error(self.active, reason, response.body)
            request = self.advance()
            if request:
                yield request
            return
        self.jobs.export("running") if self.pages_done % EXPORT_EVERY_PAGES == 0 else None
        saved = self.store.db.execute(
            "SELECT * FROM portal_jobs WHERE id=?", (self.active["id"],)
        ).fetchone()
        self.active = dict(saved)
        if self.max_pages and self.pages_done >= self.max_pages:
            raise CloseSpider("page_budget")
        if saved["status"] == "pending":
            self.pending = "page"
            yield self.refresh()
        else:
            # The next form GET supplies a fresh token. Independent detail GETs
            # do not consume it; avoid renewing a token immediately discarded.
            request = self.advance()
            if request:
                yield request

    def refreshed(self, response):
        self.archive(response, "lookup-token")
        try:
            token = decode(response.text).get("newToken")
            if not isinstance(token, str) or not token:
                raise ValueError("token_refresh_missing")
        except ValueError:
            raise CloseSpider("token_refresh_failed")
        self.session.update(token=token, token_inflight=False)
        self.save_session()
        if self.pending == "form_auth":
            return self.form_ready()
        if self.pending == "reauth":
            return self.captcha_request()
        if self.pending == "empty_check":
            return self.validate_code()
        if self.pending == "page":
            return self.search()
        return self.advance()

    def next_detail(self):
        rows = self.store.db.execute(
            f"SELECT url FROM portal_details WHERE status='pending' ORDER BY url LIMIT {READ_CONCURRENCY}"
        ).fetchall()
        return self.launch_reads([dict(r) for r in rows], "detail")

    def launch_reads(self, rows, kind):
        if not rows:
            return None
        if self.read_inflight:
            raise RuntimeError("overlapping_read_batches")
        self.read_inflight = {row["url"] for row in rows}
        if hasattr(self.crawler, "stats"):
            self.crawler.stats.max_value("portal/max_parallel_reads", len(rows))
        requests = []
        for row in rows:
            if kind == "detail":
                request = self.request(
                    "/" + row["url"],
                    self.detail,
                    cb_kwargs={"url": row["url"]},
                    meta={"portal_read_kind": kind, "portal_read_url": row["url"]},
                )
            else:
                request = self.nested_request(row)
            requests.append(request)
        # Only independent read endpoints overlap. Wait for the whole batch
        # before changing the form, CAPTCHA or one-use search token.
        for request in requests[1:]:
            self.crawler.engine.crawl(request)
        return requests[0]

    def read_finished(self, url):
        self.read_inflight.discard(url)
        self.reads_done += 1
        if self.reads_done % EXPORT_EVERY_READS == 0:
            self.jobs.export("running")
        if not self.read_inflight and not self.read_stopping:
            return self.advance()
        return None

    def detail(self, response, url):
        path, sha = self.jobs.archive(response.body)
        error = "source_error_html" if source_error_page(response.body) else None
        if not error and (
            response.css('input[name="captchaCodeVerify"]')
            or response.css('input[name="struts.token.name"]')
        ):
            error = "unexpected_search_form"
        tables = [
            table_data(t)
            for t in response.xpath("//table[not(ancestor::table) and not(.//ul[@id='menu'])]")
        ]
        data = {
            "tables": tables,
            "text": response.xpath("normalize-space(string(//body))").get(),
            "links": response.css("a::attr(href)").getall(),
        }
        with self.store.db:
            self.store.db.execute(
                "UPDATE portal_details SET status=?,raw_path=?,sha256=?,data=?,error=? WHERE url=?",
                (
                    "error" if error else "saved",
                    path,
                    sha,
                    json.dumps(data, ensure_ascii=False),
                    error,
                    url,
                ),
            )
        self.jobs.discover_grids(url)
        return self.read_finished(url)

    def next_nested(self):
        rows = self.store.db.execute(
            f"SELECT * FROM portal_nested WHERE status='pending' ORDER BY url LIMIT {READ_CONCURRENCY}"
        ).fetchall()
        return self.launch_reads([dict(r) for r in rows], "nested")

    def nested_request(self, row):
        parts = urlsplit(row["url"])
        params = {
            **dict(parse_qsl(parts.query)),
            "page": str(row["next_page"]),
            "rows": str(DEFAULT_ROWS),
            "sidx": "",
            "sord": "asc",
            "_search": "false",
        }
        if row["method"] == "POST":
            return scrapy.FormRequest(
                BASE + "/" + row["url"],
                formdata={"page": str(row["next_page"]), "rows": str(DEFAULT_ROWS)},
                callback=self.nested_results,
                errback=self.failed,
                dont_filter=True,
                cb_kwargs={"job": row},
                meta={"portal_read_kind": "nested", "portal_read_url": row["url"]},
            )
        if row["method"] != "GET":
            raise CloseSpider("unsupported_detail_grid_method")
        return self.request(
            "/" + urlunsplit(("", "", parts.path, urlencode(params), "")),
            self.nested_results,
            cb_kwargs={"job": row},
            meta={"portal_read_kind": "nested", "portal_read_url": row["url"]},
        )

    async def nested_results(self, response, job):
        try:
            item = DnrrvpItem(
                kind="portal_detail_grid",
                task=dict(job),
                rows=DEFAULT_ROWS,
                raw_path=self.jobs.archive(response.body)[0],
            )
            yield item
            await item.persisted()
        except ValueError as exc:
            path, sha = self.jobs.archive(response.body)
            with self.store.db:
                self.store.db.execute(
                    "UPDATE portal_nested SET status='error',error=? WHERE url=?",
                    (str(exc) + ":" + path + ":" + sha, job["url"]),
                )
        request = self.read_finished(job["url"])
        if request:
            yield request

    def failed(self, failure):
        reason = getattr(failure.value, "reason", classify_failure(failure.value)["reason"])
        resumable = reason in TRANSIENT_REASONS or reason in (
            "request_budget",
            "hourly_budget",
            "server_cooldown",
            "access_denied",
        )
        self.store.event(
            "portal_request_failed",
            {**classify_failure(failure.value), "reason": reason, "url": failure.request.url},
        )
        read_kind = failure.request.meta.get("portal_read_kind")
        if read_kind:
            self.read_stopping = True
            if not resumable:
                table = "portal_details" if read_kind == "detail" else "portal_nested"
                with self.store.db:
                    self.store.db.execute(
                        f"UPDATE {table} SET status='error',error=? WHERE url=?",
                        (reason, failure.request.meta["portal_read_url"]),
                    )
            raise CloseSpider(reason)
        if self.active and not resumable:
            self.jobs.error(self.active, reason)
        if self.current_detail and not resumable:
            with self.store.db:
                self.store.db.execute(
                    "UPDATE portal_details SET status='error',error=? WHERE url=?",
                    (reason, self.current_detail),
                )
        if self.current_nested and not resumable:
            with self.store.db:
                self.store.db.execute(
                    "UPDATE portal_nested SET status='error',error=? WHERE url=?",
                    (reason, self.current_nested["url"]),
                )
        raise CloseSpider(reason)

    def closed(self, reason):
        self.close_reason = reason
        if self.session:
            self.save_session()
        self.jobs.export(reason)
        atomic_json(self.output / "lookup_audit.json", self.jobs.audit(self.rows))
        atomic_json(
            self.output / "lookup_stats.json",
            {"generated_at": now(), "reason": reason, "stats": self.crawler.stats.get_stats()},
        )
        self.store.db.close()
