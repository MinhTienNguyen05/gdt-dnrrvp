"""Exercise single and batch document forms with traceable declared inputs."""

import http.cookiejar
import json
import uuid
from pathlib import Path

import scrapy
from scrapy.exceptions import CloseSpider

from dnrrvp.files import atomic_json
from dnrrvp.items import DnrrvpItem
from dnrrvp.parsing import decode, source_error_page
from dnrrvp.portal.documents import (
    ERROR_FIELDS,
    FORMS,
    DocumentStore,
    batch_input_echo,
    multipart,
    single_result,
    xls_bytes,
    xlsx_bytes,
)
from dnrrvp.portal.parsing import parse_grid
from dnrrvp.resilience import classify_failure
from dnrrvp.spiders.businesses import BASE, COOKIE_FIELDS, DnrrSpider


class DocumentLookupSpider(DnrrSpider):
    name = "gdt_document_lookup"
    custom_settings = {
        "CONCURRENT_REQUESTS": 1,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "AUTOTHROTTLE_MAX_DELAY": 15,
    }

    def __init__(self, per_kind=3, excel_format="xls", **kwargs):
        kwargs.setdefault("rows", 20)
        kwargs.setdefault("captcha_wait", 0)
        super().__init__(db="data/portal_menu/lookups.sqlite3", **kwargs)
        self.documents = DocumentStore(self.store.db)
        self.documents.plan(int(per_kind))
        self.session_file = Path("data/portal_menu/document_session.json")
        self.current_form = None
        self.stage = None
        self.witness = None
        self.batch_pages = []
        self.batch_page = 1
        if excel_format not in ("xls", "xlsx"):
            raise ValueError("unsupported_excel_format")
        self.excel_format = excel_format

    async def start(self):
        source = (
            self.session_file
            if self.session_file.exists()
            else Path("data/portal_menu/lookup_session.json")
        )
        if source.exists():
            self.session = json.loads(source.read_text())
            for attrs in self.session.get("cookies", []):
                self.jar().set_cookie(
                    http.cookiejar.Cookie(**{k: v for k, v in attrs.items() if k in COOKIE_FIELDS})
                )
        request = self.advance()
        if request:
            yield request

    def advance(self):
        self.witness = None
        self.batch_pages = []
        self.batch_page = 1
        row = self.store.db.execute(
            "SELECT * FROM document_queries WHERE status='pending' ORDER BY CASE WHEN kind LIKE '%_batch' THEN 1 ELSE 0 END,kind,id LIMIT 1"
        ).fetchone()
        self.active = dict(row) if row else None
        if not row:
            return None
        self.renewals = 0
        return self.request("/" + FORMS[row["kind"]][0], self.home)

    def archive(self, response, label):
        return self.documents.archive(
            response.body, self.active["id"] if self.active else None, label
        )

    def home(self, response):
        self.archive(response, "document_form")
        name = response.css('input[name="struts.token.name"]::attr(value)').get()
        token = response.xpath("//input[@name=$name]/@value", name=name or "").get()
        if not name or not token:
            self.documents.finish(self.active, "error", error="document_form_token_missing")
            return self.advance()
        self.current_form = response
        self.stage = "batch_upload" if self.active["kind"].endswith("_batch") else "single"
        self.session.update(token_name=name, token=token, token_inflight=False)
        self.session.setdefault("epoch", uuid.uuid4().hex)
        self.save_session()
        return self.validate_code() if self.session.get("code") else self.captcha_request()

    def code_validated(self, response):
        value = decode(response.text)
        if any(value.get(k) for k in ERROR_FIELDS if k != "strMess"):
            raise CloseSpider("document_captcha_validation_error")
        yield from super().code_validated(response)

    def search(self):
        if self.stage == "batch_read":
            return self.batch_request()
        query = json.loads(self.active["query"])
        formdata = {"captchaCodeVerify": self.session["code"]}
        self.session["token_inflight"] = True
        self.save_session()
        if self.stage == "single":
            formdata.update(query)
            return scrapy.FormRequest.from_response(
                self.current_form,
                formid=FORMS[self.active["kind"]][2],
                formdata=formdata,
                callback=self.single_done,
                errback=self.failed,
                dont_filter=True,
            )
        fields = {
            i.attrib["name"]: i.attrib.get("value", "")
            for i in self.current_form.css('form input[type="hidden"][name]')
        }
        for select in self.current_form.css("form select[name]"):
            fields[select.attrib["name"]] = (
                select.css("option[selected]::attr(value)").get()
                or select.css("option::attr(value)").get()
                or ""
            )
        fields.update(formdata)
        fields["captchaCode"] = self.session["code"]
        invoice = self.active["kind"] == "invoice_batch"
        fields.update(
            {
                "tin_col": "1",
                "mauso_col": "2",
                "kyhieu_col": "3",
                "sohd_col": "4",
                ("ttHdon" if invoice else "ttBlai"): query["status"],
            }
        )
        if invoice:
            fields.update({"hdInvoice_col": "5", "hdBuuDien_col": "6"})
        content = (xls_bytes if self.excel_format == "xls" else xlsx_bytes)(
            query["rows"], invoice=invoice
        )
        suffix = "." + self.excel_format
        self.documents.archive(content, self.active["id"], "input_excel", suffix=suffix)
        body, ctype = multipart(
            fields,
            "document-inputs" + suffix,
            content,
            content_type="application/vnd.ms-excel"
            if suffix == ".xls"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        return scrapy.Request(
            BASE + "/" + FORMS[self.active["kind"]][1],
            method="POST",
            body=body,
            headers={"Content-Type": ctype, "Referer": self.current_form.url},
            callback=self.upload_done,
            errback=self.failed,
            dont_filter=True,
        )

    async def save_result(self, status, result=None, error=None):
        item = DnrrvpItem(
            kind="document",
            task=dict(self.active),
            data={"status": status, "result": result, "error": error},
        )
        yield item
        await item.persisted()
        self.documents.export("running")
        request = self.advance()
        if request:
            yield request

    async def single_done(self, response):
        path = self.archive(response, "single_result")
        try:
            result = single_result(response.body, json.loads(self.active["query"]))
            if not result["has_values"] and self.witness is None:
                self.witness = path
                yield self.request("/" + FORMS[self.active["kind"]][0], self.home)
                return
            result.update(
                raw_path=path,
                empty_witness=self.witness,
                authentication_raw=self.last_validation_path,
            )
            async for output in self.save_result(
                "saved" if result["has_values"] else "empty_result", result
            ):
                yield output
        except ValueError as exc:
            async for output in self.save_result("error", error=str(exc)):
                yield output

    async def upload_done(self, response):
        self.archive(response, "batch_upload_response")
        if response.body.lstrip().startswith(b"{"):
            value = decode(response.text)
            errors = [str(value[k]) for k in (*ERROR_FIELDS, "message") if value.get(k)]
        else:
            errors = response.css(
                ".errorMessage::text,.actionError::text,.fieldError::text"
            ).getall()
        if source_error_page(response.body) or any(s.strip() for s in errors):
            async for output in self.save_result(
                "error", error="batch_upload_rejected:" + str(errors)
            ):
                yield output
            return
        self.stage = "batch_read"
        yield self.batch_request()

    def batch_request(self):
        endpoint = (
            "searchnhieuhoadon-get-data.html"
            if self.active["kind"] == "invoice_batch"
            else "searchnhieubienlai-get-data.html"
        )
        return scrapy.FormRequest(
            BASE + "/" + endpoint,
            formdata={
                "captchaCode": self.session["code"],
                "page": str(self.batch_page),
                "rows": "20",
            },
            callback=self.batch_done,
            errback=self.failed,
            dont_filter=True,
        )

    async def batch_done(self, response):
        path = self.archive(response, "batch_result")
        try:
            value, items = parse_grid(response.body, self.batch_page, 20)
            query = json.loads(self.active["query"])
            expected = {(r["tin"], r["mau"], r["kyhieu"], int(r["so"])) for r in query["rows"]}
            for row in items:
                try:
                    key = (
                        str(row.get("tin")),
                        str(row.get("mauso")),
                        str(row.get("kyhieu")),
                        int(row.get("sohd")),
                    )
                except (ValueError, TypeError):
                    raise ValueError("batch_document_fields_missing")
                if key not in expected:
                    raise ValueError("batch_input_mismatch")
            if not items and self.witness is None:
                self.witness = path
                yield self.validate_code()
                return
            self.batch_pages.append(value)
            if self.batch_page < int(value["total"]):
                self.batch_page += 1
                yield self.batch_request()
                return
            query = json.loads(self.active["query"])
            has_rows = any(p.get("list") for p in self.batch_pages)
            echoed = batch_input_echo(self.batch_pages, query)
            result = {
                "pages": self.batch_pages,
                "raw_path": path,
                "empty_witness": self.witness,
                "authentication_raw": self.last_validation_path,
                "input_echo_confirmed": echoed,
            }
            async for output in self.save_result(
                "saved" if has_rows else "empty_result" if echoed else "unconfirmed_empty",
                result,
            ):
                yield output
        except ValueError as exc:
            async for output in self.save_result("error", error=str(exc)):
                yield output

    def failed(self, failure):
        reason = getattr(failure.value, "reason", classify_failure(failure.value)["reason"])
        self.store.event("document_request_failed", {"reason": reason, "url": failure.request.url})
        raise CloseSpider(reason)

    def closed(self, reason):
        if reason == "finished" and self.crawler.stats.get_value("log_count/ERROR", 0):
            reason = "document_callback_error"
        elif (
            reason == "finished"
            and self.store.db.execute(
                "SELECT count(*) FROM document_queries WHERE status='pending'"
            ).fetchone()[0]
        ):
            reason = "document_queries_remaining"
        if self.session:
            self.save_session()
            # Runs under the shared crawler lock; preserve current cookie/code
            # for the menu crawler that resumes after these lookups.
            atomic_json("data/portal_menu/lookup_session.json", self.session)
        self.documents.export(reason)
        atomic_json(
            "data/portal_menu/document_stats.json",
            {"reason": reason, "stats": self.crawler.stats.get_stats()},
        )
        self.store.db.close()
