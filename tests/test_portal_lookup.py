import json
from types import SimpleNamespace

import pytest

from dnrrvp.portal import PortalJobs, detail_grids, detail_urls, parse_grid, verify_scope
from dnrrvp.spiders.portal_lookup import PortalLookupSpider
from dnrrvp.storage import Store


def grid(page=1, records=1, total=1, items=None):
    return json.dumps(
        {
            "page": page,
            "records": records,
            "total": total,
            "list": [{"id": "opaque", "extra_field": [1, None]}] if items is None else items,
            "idCqtCapTren": "10100",
        }
    ).encode()


def test_grid_rejects_missing_rows_validation_errors_and_wrong_page():
    with pytest.raises(ValueError, match="unexpected_row_count"):
        parse_grid(grid(records=2), 1, 20)
    with pytest.raises(ValueError, match="pagination_mismatch"):
        parse_grid(grid(page=2), 1, 20)
    body = json.loads(grid())
    body["fieldErrors"] = {"tin": ["invalid"]}
    with pytest.raises(ValueError, match="source_validation_error"):
        parse_grid(json.dumps(body).encode(), 1, 20)


def test_checkpoint_atomic_preserves_every_source_field_and_detects_changed_count(tmp_path):
    s = Store(tmp_path / "portal.db")
    jobs = PortalJobs(s, tmp_path)
    jobs.add("dmnhain", {"idCqtCapTren": "10100"})
    s.db.commit()
    job = dict(s.db.execute("SELECT * FROM portal_jobs").fetchone())
    with pytest.raises(ValueError):
        jobs.save(job, grid(records=2), 20)
    assert s.db.execute("SELECT count(*) FROM portal_items").fetchone()[0] == 0
    jobs.save(job, grid(), 20)
    saved = s.db.execute("SELECT payload FROM portal_items").fetchone()[0]
    assert json.loads(saved)["extra_field"] == [1, None]
    job = dict(s.db.execute("SELECT * FROM portal_jobs").fetchone())
    assert job["status"] == "complete"
    job["next_page"] = 1
    with pytest.raises(ValueError, match="source_count_changed"):
        jobs.save(job, grid(records=0, total=0, items=[]), 20)
    jobs.export("finished")
    assert json.loads((tmp_path / "lookup_coverage.json").read_text())["complete"] is False
    s.db.close()


def test_plan_seeds_unique_known_mst_and_uses_tax_office_tin(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = Store("source.db")
    with s.db:
        s.db.execute(
            "INSERT INTO catalog VALUES('','10100',?)",
            (json.dumps({"id": 2, "tin": "0100786940"}),),
        )
        s.db.execute(
            "INSERT INTO catalog VALUES('10100','10101',?)",
            (json.dumps({"id": 3, "tin": "0100786940-004"}),),
        )
        s.db.execute(
            "INSERT INTO items VALUES('t',1,1,?)", (json.dumps({"dtnt_tin": "1234567890"}),)
        )
        s.db.execute(
            "INSERT INTO items VALUES('t',1,2,?)", (json.dumps({"dtnt_tin": "1234567890"}),)
        )
    s.db.close()
    spider = PortalLookupSpider(
        source_db="source.db", sections="tbphtc,tbphcqt", date_to="25/11/2026"
    )
    jobs = list(spider.store.db.execute("SELECT * FROM portal_jobs ORDER BY seq"))
    assert len(jobs) == 2
    assert json.loads(jobs[0]["params"])["tin"] == "1234567890"
    assert json.loads(jobs[1]["params"])["tin"] == "0100786940"
    with spider.store.db:
        spider.store.db.execute("UPDATE portal_jobs SET status='complete'")
    assert spider.advance() is None
    spider.store.db.close()


def test_detail_link_uses_source_ids_and_url_encoding():
    row = {"id": "a&b", "lan_thaydoi": 2, "dtnt_tin": "0100786940", "loaitb_phanh": "1"}
    assert detail_urls("tbphtc", row) == [
        "viewtbph.html?id=a%26b&ltd=2&dtnt_tin=0100786940&loaitb_phanh=1"
    ]
    assert detail_urls("tbphtc", {}) == []


def test_empty_result_requires_verified_captcha_and_repeat_response(tmp_path):
    s = Store(tmp_path / "portal.db")
    jobs = PortalJobs(s, tmp_path)
    jobs.add("dmnhain", {})
    s.db.commit()
    job = dict(s.db.execute("SELECT * FROM portal_jobs").fetchone())
    empty = grid(records=0, total=0, items=[])
    with pytest.raises(ValueError, match="empty_result_not_confirmed"):
        jobs.save(job, empty, 20)

    def artifact(body):
        path, sha = jobs.archive(body)
        return {"path": path, "sha256": sha}

    proof = {
        "witness": artifact(empty),
        "authentication": artifact(b'{"captchaCode":"verified","strMess":null}'),
    }
    jobs.save(job, empty, 20, proof=proof)
    assert jobs.audit()["passed"]
    path = proof["witness"]["path"]
    from pathlib import Path

    Path(path).write_bytes(b"changed")
    assert not jobs.audit()["passed"]
    s.db.close()


def test_runner_stops_for_captcha_without_busy_retry(tmp_path, monkeypatch):
    from pathlib import Path

    from dnrrvp.portal_runner import run_portal

    monkeypatch.chdir(tmp_path)
    calls = []

    def worker(command, check):
        calls.append(command)
        Path("data/portal_menu/lookup_coverage.json").write_text(
            json.dumps({"reason": "awaiting_manual_captcha", "records": 12})
        )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("dnrrvp.portal_runner.subprocess.run", worker)
    run_portal(
        SimpleNamespace(
            date_from="01/01/1990", date_to="25/11/2026", requests_per_hour=1200, sections=None
        )
    )
    assert len(calls) == 1
    state = json.loads(Path("data/portal_menu/lookup_runner.json").read_text())
    assert state["status"] == "operator_required"
    assert state["reason"] == "awaiting_manual_captcha"


def test_detail_grids_follow_declared_same_origin_read_endpoints_only():
    text = """
    options_grid.url = "/gettbphdtl.html?id=source&amp;ltd=0";
    options_grid.jsonReader.root = "dtls";
    options_external.url = "https://example.com/gettbphdtl.html";
    options_external.jsonReader.root = "dtls";
    options_write.url = "/delete.html";
    options_write.jsonReader.root = "dtls";
    """
    assert detail_grids(text) == [("gettbphdtl.html?id=source&ltd=0", "dtls", "GET")]
    assert detail_grids(text.replace("&amp;ltd", "&ltd")) == [
        ("gettbphdtl.html?id=source&ltd=0", "dtls", "GET")
    ]


def test_nested_pages_keep_hidden_fields_and_unknown_pagination_is_not_complete(tmp_path):
    s = Store(tmp_path / "db")
    jobs = PortalJobs(s, tmp_path)
    url = "gettbphdtl.html?id=source&ltd=0"
    s.db.execute(
        "INSERT INTO portal_nested(url,parent_url,root,method) VALUES(?,?,'dtls','GET')",
        (url, "viewtbph.html?id=source"),
    )
    s.db.commit()
    job = dict(s.db.execute("SELECT * FROM portal_nested").fetchone())
    body = json.dumps({"id": "source", "dtls": [{"hidden": "kept", "amount": None}]}).encode()
    assert jobs.save_nested(job, body) == "coverage_unknown"
    jobs.export("finished")
    assert jobs.audit()["passed"]
    from pathlib import Path

    output = json.loads((Path(tmp_path) / "lookup_detail_rows.jsonl").read_text())
    assert output["payload"] == {"hidden": "kept", "amount": None}
    s.db.close()


def test_scope_checks_dates_and_rejects_cached_taxpayer():
    verify_scope(
        {"tin": "1234567890", "ngayTu": "1990-01-01T00:00:00"},
        {"tin": "1234567890", "ngayTu": "01/01/1990"},
    )
    with pytest.raises(ValueError, match="query_scope_mismatch:tin"):
        verify_scope({"tin": "other"}, {"tin": "1234567890"})


@pytest.mark.parametrize("verified,expected", [(True, "search"), (False, "validate")])
def test_form_reuses_only_captcha_verified_in_current_worker(verified, expected):
    from scrapy.http import HtmlResponse

    spider = PortalLookupSpider.__new__(PortalLookupSpider)
    spider.session = {"code": "existing"}
    spider.code_verified = verified
    spider.archive = lambda *args: "raw"
    spider.save_session = lambda: None
    spider.search = lambda: "search"
    spider.validate_code = lambda: "validate"
    response = HtmlResponse(
        "https://tracuuhoadon.gdt.gov.vn/dmnhain.html",
        encoding="utf-8",
        body=b'<input name="struts.token.name" value="token"><input name="token" value="fresh">',
    )
    assert spider.home(response) == expected
    assert spider.session["token"] == "fresh"


def test_next_result_page_uses_refreshed_token_without_reloading_form(tmp_path):
    import asyncio

    from scrapy.http import TextResponse

    async def check():
        s = Store(tmp_path / "db")
        jobs = PortalJobs(s, tmp_path)
        jobs.add("dmnhain", {"idCqtCapTren": "10100"})
        s.db.commit()
        spider = PortalLookupSpider.__new__(PortalLookupSpider)
        spider.store = s
        spider.jobs = jobs
        spider.active = dict(s.db.execute("SELECT * FROM portal_jobs").fetchone())
        spider.rows = 20
        spider.pages_done = 0
        spider.max_pages = 0
        spider.empty_witness = None
        spider.refresh = lambda: "refresh"
        body = grid(records=40, total=2, items=[{"id": str(i)} for i in range(20)])
        response = TextResponse(
            "https://tracuuhoadon.gdt.gov.vn/searchdmnhaincqt.html", body=body, encoding="utf-8"
        )
        outputs = []
        async for item in spider.search_results(response):
            if isinstance(item, str):
                outputs.append(item)
            else:
                jobs.save(item["task"], body, item["rows"])
                item.acknowledge()
        assert outputs == ["refresh"]
        assert spider.pending == "page"
        assert spider.active["next_page"] == 2
        assert s.db.execute("SELECT count(*) FROM portal_items").fetchone()[0] == 20
        s.db.close()

    asyncio.run(check())


@pytest.mark.parametrize(
    "reason,failures,released",
    [("hourly_budget", 0, True), ("server_cooldown", 0, False), ("access_denied", 1, False)],
)
def test_budget_increase_releases_only_local_wait_and_keeps_request_history(
    reason, failures, released
):
    import sqlite3

    from dnrrvp.portal_runner import release_local_hourly_wait

    db = sqlite3.connect(":memory:")
    db.executescript(
        "CREATE TABLE events(id INTEGER PRIMARY KEY,kind TEXT,detail TEXT); CREATE TABLE traffic_state(domain TEXT,until REAL,failures INTEGER); CREATE TABLE traffic_requests(domain TEXT,ts REAL);"
    )
    domain = "tracuuhoadon.gdt.gov.vn"
    db.execute(
        "INSERT INTO events(kind,detail) VALUES(?,?)",
        ("traffic_stop", json.dumps({"reason": reason, "retry_after_epoch": 11000})),
    )
    db.execute("INSERT INTO traffic_state VALUES(?,?,?)", (domain, 11000, failures))
    db.executemany("INSERT INTO traffic_requests VALUES(?,?)", [(domain, 9999)] * 1200)
    db.commit()
    assert not release_local_hourly_wait(db, 1200, clock=lambda: 10000)
    assert release_local_hourly_wait(db, 1800, clock=lambda: 10000) == released
    assert db.execute("SELECT until FROM traffic_state").fetchone()[0] == (0 if released else 11000)
    assert db.execute("SELECT count(*) FROM traffic_requests").fetchone()[0] == 1200
    db.close()


def test_requeue_only_network_failures_preserves_source_errors_and_rows(tmp_path):
    from dnrrvp.portal_runner import requeue_transient_errors

    s = Store(tmp_path / "db")
    PortalJobs(s, tmp_path)
    with s.db:
        s.db.execute(
            "INSERT INTO portal_details(url,status,error) VALUES('retry','error','network_retry')"
        )
        s.db.execute(
            "INSERT INTO portal_details(url,status,error) VALUES('source','error','source_error_html')"
        )
        s.db.execute("INSERT INTO portal_details(url,status) VALUES('saved','saved')")
    assert requeue_transient_errors(s.db) == 1
    assert [
        tuple(r) for r in s.db.execute("SELECT url,status,error FROM portal_details ORDER BY url")
    ] == [
        ("retry", "pending", None),
        ("saved", "saved", None),
        ("source", "error", "source_error_html"),
    ]
    assert (
        s.db.execute(
            "SELECT count(*) FROM events WHERE kind='portal_transport_requeued'"
        ).fetchone()[0]
        == 1
    )
    s.db.close()


def test_runner_recovers_network_error_then_stops_for_captcha(tmp_path, monkeypatch):
    from pathlib import Path

    from dnrrvp.portal_runner import run_portal

    monkeypatch.chdir(tmp_path)
    clock = [1000.0]
    calls = []

    def worker(command, check):
        calls.append(command)
        reason = "network_retry" if len(calls) == 1 else "awaiting_manual_captcha"
        root = Path("data/portal_menu")
        (root / "lookup_coverage.json").write_text(json.dumps({"reason": reason, "records": 12}))
        (root / "lookup_stats.json").write_text(
            json.dumps({"stats": {"log_count/ERROR": 1, "downloader/exception_count": 1}})
        )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("dnrrvp.portal_runner.subprocess.run", worker)
    monkeypatch.setattr("dnrrvp.portal_runner.time.time", lambda: clock[0])
    monkeypatch.setattr(
        "dnrrvp.portal_runner.time.sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    run_portal(
        SimpleNamespace(
            date_from="01/01/1990", date_to="25/11/2026", requests_per_hour=1800, sections=None
        )
    )
    assert len(calls) == 2
    assert clock[0] >= 1030
    assert (
        json.loads(Path("data/portal_menu/lookup_runner.json").read_text())["reason"]
        == "awaiting_manual_captcha"
    )
    assert json.loads(Path("data/portal_menu/lookup_restart.json").read_text())["failures"] == 1


def parallel_spider(tmp_path):
    s = Store(tmp_path / "db")
    spider = PortalLookupSpider.__new__(PortalLookupSpider)
    spider.store = s
    spider.jobs = PortalJobs(s, tmp_path)
    spider.read_inflight = set()
    spider.read_stopping = False
    spider.reads_done = 0
    queued = []
    spider.crawler = SimpleNamespace(engine=SimpleNamespace(crawl=queued.append))
    return spider, queued


@pytest.mark.parametrize("count", [3, 4])
def test_parallel_detail_callbacks_out_of_order_keep_urls_and_wait_for_batch(tmp_path, count):
    from scrapy.http import HtmlResponse

    spider, queued = parallel_spider(tmp_path)
    urls = ["viewtbph.html?id=" + str(i) for i in range(count)]
    with spider.store.db:
        spider.store.db.executemany(
            "INSERT INTO portal_details(url,status) VALUES(?,'pending')", [(url,) for url in urls]
        )
    first = spider.next_detail()
    assert len(queued) == count - 1
    assert len(spider.read_inflight) == count
    # No search or token transition may start while independent GETs are active.
    assert spider.advance() is None
    spider.advance = lambda: "advance"
    requests = [queued[-1], first, *queued[:-1]]
    for index, request in enumerate(requests):
        body = f"<body><table><tr><td>{request.cb_kwargs['url']}</td></tr></table></body>".encode()
        response = HtmlResponse(request.url, request=request, body=body, encoding="utf-8")
        result = spider.detail(response, **request.cb_kwargs)
        assert result == ("advance" if index == count - 1 else None)
    for row in spider.store.db.execute("SELECT url,data,status FROM portal_details"):
        assert row["status"] == "saved"
        assert row["url"] in json.loads(row["data"])["text"]
    spider.store.db.close()


@pytest.mark.parametrize("count", [3, 4])
def test_parallel_nested_callbacks_persist_each_source_before_next_batch(tmp_path, count):
    import asyncio

    from scrapy.http import TextResponse

    async def check():
        spider, queued = parallel_spider(tmp_path)
        with spider.store.db:
            for i in range(count):
                spider.store.db.execute(
                    "INSERT INTO portal_nested(url,parent_url,root,method) VALUES(?,?,'dtls','GET')",
                    (f"gettbphdtl.html?id={i}", f"viewtbph.html?id={i}"),
                )
        first = spider.next_nested()
        spider.advance = lambda: "advance"
        for index, request in enumerate([*queued, first]):
            job = request.cb_kwargs["job"]
            ident = job["url"].split("=")[-1]
            body = json.dumps({"id": ident, "dtls": [{"issuer": ident}]}).encode()
            response = TextResponse(request.url, request=request, body=body, encoding="utf-8")
            outputs = []
            async for item in spider.nested_results(response, **request.cb_kwargs):
                if isinstance(item, str):
                    outputs.append(item)
                else:
                    spider.jobs.save_nested(item["task"], body, item["rows"])
                    item.acknowledge()
            assert outputs == (["advance"] if index == count - 1 else [])
        assert spider.jobs.audit()["passed"]
        for row in spider.store.db.execute("SELECT url,data FROM portal_nested_pages"):
            assert json.loads(row["data"])["dtls"][0]["issuer"] == row["url"].split("=")[-1]
        spider.store.db.close()

    asyncio.run(check())


def test_detail_source_retry_is_bounded_and_keeps_original_raw_evidence(tmp_path):
    from dnrrvp.portal_runner import requeue_detail_source_errors

    s = Store(tmp_path / "db")
    PortalJobs(s, tmp_path)
    error = "detail_grid_rows_missing:data/raw/evidence.bin:sha"
    with s.db:
        s.db.execute(
            "INSERT INTO portal_nested(url,root,method,status,error) VALUES('gettbphdtl.html?id=1','dtls','GET','error',?)",
            (error,),
        )
    assert requeue_detail_source_errors(s.db) == 1
    with s.db:
        s.db.execute("UPDATE portal_nested SET status='error',error=?", (error,))
    assert requeue_detail_source_errors(s.db) == 0
    evidence = json.loads(
        s.db.execute(
            "SELECT detail FROM events WHERE kind='portal_detail_source_retry'"
        ).fetchone()[0]
    )
    assert evidence["error"] == error
    s.db.close()


def test_background_runner_starts_own_session_and_confirms_pid(tmp_path, monkeypatch):
    import os
    import subprocess
    from pathlib import Path

    from dnrrvp.portal_runner import launch_background

    monkeypatch.chdir(tmp_path)
    captured = {}

    def start(command, **kwargs):
        captured.update(kwargs)
        captured["command"] = command
        Path("data/portal_menu/runner.pid").write_text("321")
        return SimpleNamespace(pid=321, poll=lambda: None)

    monkeypatch.setattr("dnrrvp.portal_runner.subprocess.Popen", start)
    result = launch_background(
        SimpleNamespace(
            date_from="01/01/1990", date_to="25/11/2026", requests_per_hour=1800, sections=None
        )
    )
    assert result["status"] == "started"
    assert result["pid"] == 321
    if os.name == "nt":
        assert captured["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP
        assert captured["creationflags"] & subprocess.DETACHED_PROCESS
    else:
        assert captured["start_new_session"] is True
    assert captured["stdin"] == subprocess.DEVNULL
    assert "--detach" not in captured["command"]


@pytest.mark.parametrize("verified,expected", [(True, "search"), (False, "validate")])
def test_consumed_token_returned_by_form_is_renewed_before_authentication(verified, expected):
    from scrapy.http import HtmlResponse, TextResponse

    spider = PortalLookupSpider.__new__(PortalLookupSpider)
    spider.session = {"code": "existing", "token": "used", "token_inflight": True}
    spider.code_verified = verified
    spider.archive = lambda *args: "raw"
    spider.save_session = lambda: None
    spider.search = lambda: "search"
    spider.validate_code = lambda: "validate"
    spider.refresh = lambda: "renew"
    response = HtmlResponse(
        "https://tracuuhoadon.gdt.gov.vn/tbphtc.html",
        encoding="utf-8",
        body=b'<input name="struts.token.name" value="token"><input name="token" value="used">',
    )
    assert spider.home(response) == "renew"
    assert spider.pending == "form_auth"
    renewed = TextResponse(response.url, body=b'{"newToken":"fresh"}', encoding="utf-8")
    assert spider.refreshed(renewed) == expected
    assert spider.session["token"] == "fresh"
    assert not spider.session["token_inflight"]


def test_completed_query_advances_without_unused_token_refresh(tmp_path):
    import asyncio

    from scrapy.http import TextResponse

    async def check():
        s = Store(tmp_path / "db")
        jobs = PortalJobs(s, tmp_path)
        jobs.add("dmnhain", {"idCqtCapTren": "10100"})
        s.db.commit()
        spider = PortalLookupSpider.__new__(PortalLookupSpider)
        spider.store = s
        spider.jobs = jobs
        spider.active = dict(s.db.execute("SELECT * FROM portal_jobs").fetchone())
        spider.rows = 20
        spider.pages_done = 0
        spider.max_pages = 0
        spider.empty_witness = None
        spider.advance = lambda: "next_form"

        def unused_refresh():
            raise AssertionError("redundant token refresh")

        spider.refresh = unused_refresh
        body = grid()
        response = TextResponse(
            "https://tracuuhoadon.gdt.gov.vn/searchdmnhaincqt.html", body=body, encoding="utf-8"
        )
        outputs = []
        async for item in spider.search_results(response):
            if isinstance(item, str):
                outputs.append(item)
            else:
                jobs.save(item["task"], body, item["rows"])
                item.acknowledge()
        assert outputs == ["next_form"]
        assert s.db.execute("SELECT status FROM portal_jobs").fetchone()[0] == "complete"
        s.db.close()

    asyncio.run(check())


def test_planning_cache_avoids_reseeding_and_detects_new_source_records(tmp_path):
    from dnrrvp.portal.planning import plan_jobs

    source_path = tmp_path / "source.db"
    source = Store(source_path)
    with source.db:
        source.db.execute(
            "INSERT INTO items VALUES(?,1,1,?)", ("t", json.dumps({"dtnt_tin": "1234567890"}))
        )
    source.db.close()
    s = Store(tmp_path / "jobs.db")
    jobs = PortalJobs(s, tmp_path)
    args = (jobs, str(source_path), ["tbphtc"], "01/01/1990", "25/11/2026")
    plan_jobs(*args)
    queries = []
    s.db.set_trace_callback(queries.append)
    plan_jobs(*args)
    assert json.loads((tmp_path / "lookup_plan.json").read_text())["cached"]
    assert not any(q.startswith("INSERT OR IGNORE INTO portal_jobs") for q in queries)
    source = Store(source_path)
    with source.db:
        source.db.execute(
            "INSERT INTO items VALUES(?,1,2,?)", ("t", json.dumps({"dtnt_tin": "1234567891"}))
        )
    source.db.close()
    plan_jobs(*args)
    assert s.db.execute("SELECT count(*) FROM portal_jobs").fetchone()[0] == 2
    s.db.close()
