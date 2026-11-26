import json
import os
import subprocess
import sys
from pathlib import Path

from dnrrvp.operations import audit
from dnrrvp.storage import Store

ROOT = Path(__file__).resolve().parents[1]


def run(
    tmp_path,
    max_pages=0,
    poisoned=False,
    rows=15,
    empty=False,
    short=False,
    timeout=False,
    failure_kind="timeout",
):
    script = (
        """
from scrapy.settings import Settings
from scrapy.crawler import CrawlerProcess
from tests.fake import FakeSpider
from tldextract import TLDExtract
import scrapy.downloadermiddlewares.cookies as cookies
cookies._split_domain=TLDExtract(suffix_list_urls=(),cache_dir=None,include_psl_private_domains=True)
s=Settings();s.setmodule('dnrrvp.settings')
s.set('DOWNLOAD_HANDLERS',{'https':'tests.fake.FakeHandler'})
s.set('DOWNLOAD_DELAY',0);s.set('DOWNLOAD_DELAY_JITTER',0)
s.set('AUTOTHROTTLE_ENABLED',False);s.set('DN_BATCH_SIZE',0)
s.set('LOG_LEVEL','ERROR')
s.set('DN_TEST_POISON_UNIT',POISONED)
s.set('DN_TEST_EMPTY_UNIT',EMPTY_VALUE)
s.set('DN_TEST_SHORT_UNIT',SHORT_VALUE)
s.set('DN_TEST_TIMEOUT_ONCE',TIMEOUT_VALUE)
s.set('DN_TEST_FAILURE_KIND',FAILURE_KIND_VALUE)
r=CrawlerProcess(s);c=r.create_crawler(FakeSpider)
r.crawl(c,max_pages=MAX_PAGES,captcha_wait=0,rows=ROWS)
r.start()
if c.spider.close_reason in ('network_retry','server_cooldown'): raise SystemExit(3)
assert not c.stats.get_value('log_count/ERROR',0)
""".replace("MAX_PAGES", str(max_pages))
        .replace("POISONED", str(poisoned))
        .replace("EMPTY_VALUE", str(empty))
        .replace("SHORT_VALUE", str(short))
        .replace("TIMEOUT_VALUE", str(timeout))
        .replace("ROWS", str(rows))
        .replace("FAILURE_KIND_VALUE", repr(failure_kind))
    )
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH=str(ROOT)),
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_cookie_and_one_use_token_survive_stop_and_resume(tmp_path):
    first = run(tmp_path, 1)
    assert first.returncode == 0, first.stderr
    state = json.loads((tmp_path / "server-state.json").read_text())
    assert state["posts"] == 1 and state["consumed"]
    second = run(tmp_path)
    assert second.returncode == 0, second.stderr
    store = Store(tmp_path / "data/dnrrvp.sqlite3")
    assert store.summary()["complete"]
    assert store.summary()["records"] == 32
    assert store.summary()["pages"] == 4
    assert audit(store)["passed"]
    state = json.loads((tmp_path / "server-state.json").read_text())
    assert state["posts"] == 4
    assert state["refreshes"] >= 4


def test_poisoned_unit_is_deferred_without_stopping_healthy_units(tmp_path):
    result = run(tmp_path, poisoned=True)
    assert result.returncode == 0, result.stderr
    store = Store(tmp_path / "data/dnrrvp.sqlite3")
    assert store.summary()["records"] == 31

    assert store.summary()["tasks"] == {"complete": 1, "retry": 1}
    failed = store.db.execute("SELECT * FROM tasks WHERE status='retry'").fetchone()
    assert failed["next_page"] == 2
    assert failed["attempts"] == 1 and failed["retry_at"] > 0
    assert not store.summary()["complete"]
    assert audit(store)["passed"]
    for attempt in (2, 3):
        with store.db:
            store.db.execute("UPDATE tasks SET retry_at=0 WHERE status='retry'")
        retried = run(tmp_path, poisoned=True)
        assert retried.returncode == 0, retried.stderr
        saved = store.db.execute("SELECT * FROM tasks WHERE id='10100/10100'").fetchone()
        assert saved["attempts"] == attempt
        assert saved["next_page"] == 2
    assert saved["status"] == "blocked"
    assert store.summary()["records"] == 31


def test_invalid_pagination_keeps_checkpoint_continues_others_and_can_recover(tmp_path):
    first = run(tmp_path, rows=15, failure_kind="pagination")
    assert first.returncode == 0, first.stderr
    store = Store(tmp_path / "data/dnrrvp.sqlite3")
    task = store.db.execute("SELECT * FROM tasks WHERE id='10100/10100'").fetchone()
    assert task["status"] == "retry" and task["error"] == "pagination_mismatch"
    assert task["next_page"] == 2 and task["expected_records"] == 16
    assert task["attempts"] == 1 and task["retry_at"] > 0
    assert store.summary()["tasks"] == {"complete": 1, "retry": 1}
    assert store.summary()["records"] == 31
    assert audit(store)["passed"]
    events = [
        json.loads(r[0])
        for r in store.db.execute("SELECT detail FROM events WHERE kind='search_failed'")
    ]
    assert len(events) == 3 and all(x["page"] == 2 for x in events)
    original = tuple(
        store.db.execute("SELECT * FROM pages WHERE task_id='10100/10100' AND page=1").fetchone()
    )
    # Expire the offline fixture's task cooldown, then simulate a healthy source.
    with store.db:
        store.db.execute("UPDATE tasks SET retry_at=0 WHERE status='retry'")
    resumed = run(tmp_path, rows=15)
    assert resumed.returncode == 0, resumed.stderr
    assert store.summary()["complete"] and store.summary()["records"] == 32
    assert (
        tuple(
            store.db.execute(
                "SELECT * FROM pages WHERE task_id='10100/10100' AND page=1"
            ).fetchone()
        )
        == original
    )
    assert audit(store)["passed"]
