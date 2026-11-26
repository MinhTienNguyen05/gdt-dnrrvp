import json
import math
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from scrapy.core.downloader.handlers.base import BaseDownloadHandler
from scrapy.exceptions import (
    DownloadConnectionRefusedError,
    DownloadFailedError,
    DownloadTimeoutError,
    ResponseDataLossError,
)
from scrapy.http import HtmlResponse
from twisted.internet.error import ConnectionLost
from twisted.python.failure import Failure
from twisted.web.client import ResponseFailed

from dnrrvp.spiders.businesses import DnrrSpider


class FakeSpider(DnrrSpider):
    async def captcha(self, response):
        self.session["code"] = "abc1234"
        self.save_session()
        yield self.validate_code()


class FakeHandler(BaseDownloadHandler):
    async def download_request(self, request):
        file = Path("server-state.json")
        state = (
            json.loads(file.read_text())
            if file.exists()
            else {"token": 0, "consumed": False, "posts": 0, "refreshes": 0}
        )
        path = urlparse(request.url).path
        headers = {}
        if path == "/robots.txt":
            return HtmlResponse(request.url, body=b"User-agent: *\nAllow: /", request=request)
        if path == "/dnrrvp.html":
            body = f'<input name="struts.token.name" value="token"><input name="token" value="T{state["token"]}">'
            headers = {"Set-Cookie": "JSESSIONID=constant-session; Path=/; Secure; HttpOnly"}
        else:
            assert b"JSESSIONID=constant-session" in request.headers.get("Cookie", b""), (
                "cookie was lost"
            )
            params = (
                parse_qs(request.body.decode())
                if request.method == "POST"
                else parse_qs(urlparse(request.url).query)
            )
            if path == "/listdmcqt.html":
                body = json.dumps(
                    {
                        "listCqts": [{"ma": "10100", "ten": "Parent"}]
                        if params["cap"] == ["c"]
                        else [{"ma": "10100", "ten": "Parent"}, {"ma": "10101", "ten": "Child"}]
                    }
                )
            elif path == "/Captcha.jpg":
                body = "image-not-used-by-fake-spider"
            elif path == "/validcode.html":
                body = json.dumps({"strMess": None, "captchaCode": params["captchaCode"][0]})
            elif path == "/getnewtoken.html":
                state["token"] += 1
                state["consumed"] = False
                state["refreshes"] += 1
                body = json.dumps({"newToken": "T" + str(state["token"])})
            elif path == "/searchdnrrvpcqt.html":
                assert request.method == "POST"
                assert params["token"] == ["T" + str(state["token"])], "stale token was sent"
                assert not state["consumed"], "a one-use token was replayed"
                state["consumed"] = True
                state["posts"] += 1
                page = int(params["page"][0])
                rows = int(params["rows"][0])
                assert 15 <= rows <= 50
                if self.crawler.settings.get("DN_TEST_FAILURE_KIND") == "source_html" and params[
                    "idCqtQuanLy"
                ] == ["10100"]:
                    file.write_text(json.dumps(state))
                    return HtmlResponse(
                        request.url,
                        body="<html><body>Có l?i x?y ra. Hãy liên h? v?i admin ?? bi?t thêm chi ti?t.</body></html>".encode(
                            "latin1"
                        ),
                        encoding="utf-8",
                        request=request,
                    )
                if self.crawler.settings.getbool("DN_TEST_TIMEOUT_ONCE") and not state.get(
                    "timedout"
                ):
                    state["timedout"] = True
                    file.write_text(json.dumps(state))
                    kind = self.crawler.settings.get("DN_TEST_FAILURE_KIND", "timeout")
                    if kind == "download_failed":
                        cause = ResponseFailed([Failure(ConnectionLost("simulated disconnection"))])
                        raise DownloadFailedError("wrapped transport failure") from cause
                    if kind == "refused":
                        raise DownloadConnectionRefusedError("simulated connection refusal")
                    if kind == "data_loss":
                        raise ResponseDataLossError("simulated truncated response")
                    if kind == "503":
                        return HtmlResponse(
                            request.url, status=503, headers={"Retry-After": "120"}, request=request
                        )
                    raise DownloadTimeoutError("simulated loss after consuming POST token")
                records = 16
                empty = self.crawler.settings.getbool("DN_TEST_EMPTY_UNIT") and params[
                    "idCqtQuanLy"
                ] == ["10100"]
                short = self.crawler.settings.getbool("DN_TEST_SHORT_UNIT") and params[
                    "idCqtQuanLy"
                ] == ["10100"]
                if empty:
                    records = 0
                if short:
                    records = 4
                count = min(rows, records - (page - 1) * rows)
                if short:
                    count = 2
                poisoned = (
                    self.crawler.settings.getbool("DN_TEST_POISON_UNIT")
                    and params["idCqtQuanLy"] == ["10100"]
                    and page == 2
                )
                body = json.dumps(
                    {
                        "page": page,
                        "records": records,
                        "total": math.ceil(records / rows),
                        "idCqtCapTren": "10100",
                        "idCqtQuanLy": params["idCqtQuanLy"][0],
                        "paramSearch": {"cqtCuc": "10100", "cqtQl": params["idCqtQuanLy"][0]},
                        "list": [
                            {
                                "dtnt_tin_ten": f"Company {params['idCqtQuanLy'][0]} {(page - 1) * rows + i}"
                            }
                            for i in range(count)
                        ]
                        if not (poisoned or empty)
                        else None,
                    }
                )
                if (
                    self.crawler.settings.get("DN_TEST_FAILURE_KIND") == "pagination"
                    and params["idCqtQuanLy"] == ["10100"]
                    and page == 2
                ):
                    value = json.loads(body)
                    value.update(records="56", total="2")
                    body = json.dumps(value)
            else:
                raise AssertionError(path)
        file.write_text(json.dumps(state))
        return HtmlResponse(
            request.url, body=body.encode(), headers=headers, encoding="utf-8", request=request
        )
