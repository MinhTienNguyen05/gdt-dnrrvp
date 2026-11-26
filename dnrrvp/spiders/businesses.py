import asyncio
import http.cookiejar
import io
import json
import uuid
from pathlib import Path
from urllib.parse import urlencode

import scrapy
from PIL import Image
from scrapy.exceptions import CloseSpider

from dnrrvp.files import atomic_bytes, atomic_json
from dnrrvp.items import DnrrvpItem
from dnrrvp.middlewares import TrafficStop
from dnrrvp.parsing import catalog, decode, results, source_error_page
from dnrrvp.resilience import classify_failure
from dnrrvp.storage import Store, now

BASE = "https://tracuuhoadon.gdt.gov.vn"
COOKIE_FIELDS = (
    "version",
    "name",
    "value",
    "port",
    "port_specified",
    "domain",
    "domain_specified",
    "domain_initial_dot",
    "path",
    "path_specified",
    "secure",
    "expires",
    "discard",
    "comment",
    "comment_url",
    "rest",
    "rfc2109",
)


class DnrrSpider(scrapy.Spider):
    name = "dnrrvp"
    allowed_domains = ["tracuuhoadon.gdt.gov.vn"]

    def __init__(
        self,
        db="data/dnrrvp.sqlite3",
        rows=15,
        captcha_mode="auto",
        captcha_wait=600,
        captcha_length=6,
        parent=None,
        max_pages=0,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.store = Store(db)
        self.rows = int(rows)
        if not 15 <= self.rows <= 50:
            raise ValueError("rows must be between 15 and 50; 100 is never allowed")
        self.mode = captcha_mode
        self.wait = int(captcha_wait)
        self.length = int(captcha_length)
        self.parent = parent
        self.max_pages = int(max_pages)
        self.pages_done = 0
        self.active = None
        self.pending = None
        self.session = {}
        self.session_file = Path("data/session.json")
        self.catalog_queue = []
        self.task_queue = None
        self.captcha_tries = 0
        self.renewals = 0
        self.refresh_recovery = False
        self.busy = False
        self.null_retries = 0
        self.empty_observation = None
        self.empty_checked = False
        self.last_validation_path = None

    def jar(self):
        from scrapy.downloadermiddlewares.cookies import CookiesMiddleware

        return next(
            m
            for m in self.crawler.engine.downloader.middleware.middlewares
            if isinstance(m, CookiesMiddleware)
        ).jars[None]

    def save_session(self):
        cookies = []
        for cookie in self.jar():
            attributes = dict(vars(cookie))
            attributes["rest"] = attributes.pop("_rest")
            cookies.append({k: v for k, v in attributes.items() if k in COOKIE_FIELDS})
        self.session["cookies"] = cookies
        self.session["saved_at"] = now()
        atomic_json(self.session_file, self.session)

    async def start(self):
        if self.session_file.exists():
            self.session = json.loads(self.session_file.read_text())
            for attributes in self.session.get("cookies", []):
                self.jar().set_cookie(
                    http.cookiejar.Cookie(
                        **{k: v for k, v in attributes.items() if k in COOKIE_FIELDS}
                    )
                )
            answer = self.session.get("answer_file")
            if not self.session.get("code") and answer and Path(answer).exists():
                self.session["code"] = Path(answer).read_text().strip() or None
            if self.session.get("token") and self.session.get("token_name"):
                self.pending = "catalog"
                yield self.refresh()
                return
        yield self.request("/dnrrvp.html", self.home)

    def request(self, path, callback, **kwargs):
        return scrapy.Request(
            BASE + path,
            callback=callback,
            errback=self.failed,
            dont_filter=True,
            headers={"Referer": BASE + "/dnrrvp.html"},
            **kwargs,
        )

    def archive(self, response, label):
        path = Path("data/raw") / f"{label}-{uuid.uuid4().hex}.bin"
        atomic_bytes(path, response.body)
        return str(path)

    def home(self, response):
        self.empty_observation = None
        self.archive(response, "home")
        name = response.css('input[name="struts.token.name"]::attr(value)').get()
        token = response.css(f'input[name="{name}"]::attr(value)').get() if name else None
        if not name or not token:
            raise CloseSpider("home_token_missing")
        self.session.update(
            token_name=name, token=token, code=None, epoch=uuid.uuid4().hex, created_at=now()
        )
        self.save_session()
        if self.task_queue is None:
            yield self.request("/listdmcqt.html?cap=c", self.provinces)
        else:
            if self.pending == "next":
                self.active = None
            yield self.captcha_request()

    def provinces(self, response):
        self.archive(response, "provinces")
        provinces = catalog(response.text)
        if not provinces:
            raise CloseSpider("empty_province_catalog")
        self.store.catalog("", provinces)
        self.save_session()
        complete = {
            r[0]
            for r in self.store.db.execute("SELECT parent FROM discoveries WHERE status='complete'")
        }
        self.catalog_queue = [str(x["ma"]) for x in provinces if str(x["ma"]) not in complete]
        yield self.next_catalog()

    def next_catalog(self):
        if self.catalog_queue:
            parent = self.catalog_queue.pop(0)
            return self.request(
                "/listdmcqt.html?" + urlencode({"cap": "cc", "byma": "true", "cqt": parent}),
                self.children,
                cb_kwargs={"parent": parent},
            )
        self.store.plan(self.rows)
        self.task_queue = iter(self.store.tasks(self.parent))
        if self.session.get("code"):
            return self.advance()
        return self.captcha_request()

    def children(self, response, parent):
        self.archive(response, "units-" + parent)
        self.store.catalog(parent, catalog(response.text))
        self.save_session()
        yield self.next_catalog()

    def captcha_request(self):
        return self.request("/Captcha.jpg?" + urlencode({"_": uuid.uuid4().hex}), self.captcha)

    async def captcha(self, response):
        self.empty_observation = None
        self.empty_checked = False
        try:
            with Image.open(io.BytesIO(response.body)) as image:
                image.verify()
        except Exception as exc:
            raise CloseSpider("invalid_captcha_image") from exc
        label = uuid.uuid4().hex
        image_path = Path("data/captcha") / (label + ".jpg")
        answer = Path("data/captcha") / (label + ".txt")
        atomic_bytes(image_path, response.body)
        self.session.update(captcha_image=str(image_path), answer_file=str(answer), code=None)
        self.save_session()
        self.captcha_tries += 1
        atomic_json(
            "reports/captcha-pending.json",
            {
                "image": str(image_path),
                "answer_file": str(answer),
                "created_at": now(),
                "session_epoch": self.session["epoch"],
            },
        )
        if self.mode == "auto":
            from dnrrvp.captcha import solve

            try:
                report = await asyncio.to_thread(solve, image_path, self.length, 40)
            except (ImportError, RuntimeError, OSError, ValueError) as exc:
                report = {"selected": None, "error": str(exc)}
            atomic_json(Path("data/captcha") / (label + "-ocr.json"), report)
            if report["selected"]:
                atomic_bytes(answer, report["selected"].encode())
                self.session["code"] = report["selected"]
                self.save_session()
                yield self.validate_code()
                return
        self.logger.warning(
            "CAPTCHA: open %s; write answer to %s. Waiting %ss", image_path, answer, self.wait
        )
        for _ in range(self.wait):
            if answer.exists() and answer.read_text().strip():
                self.session["code"] = answer.read_text().strip()
                self.save_session()
                yield self.validate_code()
                return
            await asyncio.sleep(1)
        raise CloseSpider("awaiting_manual_captcha")

    def validate_code(self):
        return scrapy.FormRequest(
            BASE + "/validcode.html",
            formdata={"captchaCode": self.session["code"]},
            callback=self.code_validated,
            errback=self.failed,
            dont_filter=True,
        )

    def code_validated(self, response):
        self.last_validation_path = self.archive(response, "captcha-validation")
        value = decode(response.text)
        if value.get("strMess"):
            self.empty_observation = None
            self.empty_checked = False
            self.session["code"] = None
            self.save_session()
            if self.captcha_tries < 3:
                yield self.captcha_request()
                return
            if self.mode == "auto":
                self.mode = "manual"
                self.captcha_tries = 0
                yield self.captcha_request()
                return
            raise CloseSpider("captcha_rejected")
        self.save_session()
        self.empty_checked = True
        if self.active:
            yield self.search()
        else:
            yield self.advance()

    def advance(self):
        self.active = next(self.task_queue, None)
        if not self.active:
            return None
        self.empty_observation = None
        self.empty_checked = False
        self.store.status(self.active, "running")
        return self.search()

    def search(self):
        if self.busy:
            raise CloseSpider("concurrent_search_forbidden")
        self.busy = True
        self.session["token_inflight"] = True
        self.save_session()
        data = {
            "mstNhaIn": "",
            "idCqtCapTren": self.active["parent"],
            "idCqtQuanLy": self.active["child"],
            "captchaCode": self.session["code"],
            "struts.token.name": self.session["token_name"],
            self.session["token_name"]: self.session["token"],
            "page": str(self.active["next_page"]),
            "rows": str(self.active["rows"]),
            "sidx": "",
            "sord": "asc",
            "_search": "false",
        }
        return scrapy.FormRequest(
            BASE + "/searchdnrrvpcqt.html",
            formdata=data,
            callback=self.search_results,
            errback=self.failed,
            dont_filter=True,
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": BASE + "/dnrrvp.html"},
        )

    async def search_results(self, response):
        self.busy = False
        path = self.archive(response, "results")
        try:
            if source_error_page(response.body):
                raise ValueError("source_error_html")
            parsed = results(
                response.text,
                self.active["next_page"],
                self.active["rows"],
                (self.active["parent"], self.active["child"]),
                allow_short=True,
            )
            if parsed["empty_candidate"]:
                if not (
                    self.empty_observation and self.empty_checked and self.last_validation_path
                ):
                    self.empty_observation = path
                    self.empty_checked = False
                    self.pending = "reauth_check"
                    yield self.refresh()
                    return
                import hashlib

                def artifact(location):
                    return {
                        "path": str(Path(location).resolve()),
                        "sha256": hashlib.sha256(Path(location).read_bytes()).hexdigest(),
                    }

                parsed["verification"] = {
                    "witness": artifact(self.empty_observation),
                    "authentication": artifact(self.last_validation_path),
                }
            item = DnrrvpItem(
                kind="page",
                task=dict(self.active),
                data=parsed,
                raw_path=path,
                session=self.session["epoch"],
            )
            yield item
            mismatch = await item.persisted()
        except ValueError as exc:
            reason = str(exc)
            self.store.event(
                "search_failed",
                {
                    "task": self.active["id"],
                    "page": self.active["next_page"],
                    "reason": reason,
                    "raw": path,
                },
            )
            immediate_retries = 0 if self.active.get("attempts", 0) >= 1 else 2
            if (
                reason in ("null_result_rows", "pagination_mismatch")
                and self.null_retries < immediate_retries
            ):
                self.null_retries += 1
                self.pending = "reauth_check"
                yield self.refresh()
                return
            if reason in ("token_rejected", "captcha_rejected") and self.renewals < 3:
                self.renewals += 1
                self.session["code"] = None
                self.pending = "reauth"
                yield self.refresh()
                return
            if reason in (
                "null_result_rows",
                "invalid_result_rows",
                "unexpected_row_count",
                "source_changed_during_query",
                "page_content_changed",
                "source_error_html",
                "pagination_mismatch",
            ):
                self.store.defer(self.active, reason)
                self.active = None
                self.null_retries = 0
                self.renewals = 0
                self.pending = "next"
                # The failed POST may have consumed the token. Refresh before
                # advancing; leave the failed unit's page checkpoint untouched.
                yield self.refresh()
                return
            self.store.status(self.active, "blocked", reason)
            raise CloseSpider(reason)
        self.captcha_tries = 0
        self.empty_observation = None
        self.null_retries = 0
        self.renewals = 0
        self.pages_done += 1
        self.session["token_inflight"] = False
        self.save_session()
        atomic_json("reports/coverage.json", self.store.summary())
        if mismatch:
            self.store.defer(self.active, "reported_count_mismatch")
        if self.max_pages and self.pages_done >= self.max_pages:
            if parsed["next_page"] and not mismatch:
                self.store.status(self.active, "pending", "page_budget")
            raise CloseSpider("page_budget")
        if mismatch:
            self.active = None
            self.pending = "next"
            yield self.refresh()
            return
        self.pending = "page" if parsed["next_page"] else "next"
        if parsed["next_page"]:
            self.active["next_page"] = parsed["next_page"]
        yield self.refresh()

    def refresh(self):
        return self.request(
            "/getnewtoken.html?"
            + urlencode(
                {"token": self.session["token"], "struts.token.name": self.session["token_name"]}
            ),
            self.refreshed,
        )

    def refreshed(self, response):
        self.archive(response, "token-refresh")
        try:
            value = decode(response.text)
            token = value.get("newToken")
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
        if self.pending == "catalog":
            yield self.request("/listdmcqt.html?cap=c", self.provinces)
        elif self.pending == "reauth":
            yield self.captcha_request()
        elif self.pending == "reauth_check":
            yield self.validate_code()
        elif self.pending == "page":
            yield self.search()
        else:
            request = self.advance()
            if request:
                yield request

    def failed(self, failure):
        self.busy = False
        diagnostic = (
            {"reason": failure.value.reason, "transient": False, "chain": []}
            if isinstance(failure.value, TrafficStop)
            else classify_failure(failure.value)
        )
        reason = diagnostic["reason"]
        if self.active:
            saved = self.store.db.execute(
                "SELECT status FROM tasks WHERE id=?", (self.active["id"],)
            ).fetchone()
            if saved and saved[0] != "complete":
                self.store.status(self.active, "retry", reason)
        self.store.event(
            "request_failed",
            {
                **diagnostic,
                "task": self.active["id"] if self.active else None,
                "page": self.active["next_page"] if self.active else None,
                "token_inflight": bool(self.session.get("token_inflight")),
            },
        )
        self.save_session()
        raise CloseSpider(reason)

    def closed(self, reason):
        if reason == "finished":
            statuses = self.store.summary()["tasks"]
            if statuses.get("retry"):
                reason = "unit_retries_pending"
            elif statuses.get("blocked"):
                reason = "unit_failures_remaining"
        self.close_reason = reason
        if self.active:
            saved = self.store.db.execute(
                "SELECT status FROM tasks WHERE id=?", (self.active["id"],)
            ).fetchone()
            if saved and saved[0] == "running":
                self.store.status(self.active, "pending", reason)
        if self.session:
            self.save_session()
        atomic_json("reports/coverage.json", self.store.summary())
        atomic_json(
            "reports/crawl-stats.json",
            {
                "reason": reason,
                "summary": self.store.summary(),
                "scrapy_stats": self.crawler.stats.get_stats(),
            },
        )
        self.store.db.close()
