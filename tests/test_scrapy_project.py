import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from dnrrvp import locking as fcntl
from dnrrvp.items import DnrrvpItem
from dnrrvp.operations import audit
from dnrrvp.pipelines import DnrrvpPipeline
from dnrrvp.storage import Store

ROOT = Path(__file__).resolve().parents[1]


def native_crawl(directory):
    (directory / "scrapy.cfg").write_text("[settings]\ndefault = tests.native_settings\n")
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "scrapy",
            "crawl",
            "dnrrvp",
            "-a",
            "rows=50",
            "-a",
            "captcha_wait=0",
            "-O",
            "batches.jsonl",
        ],
        cwd=directory,
        env=dict(os.environ, PYTHONPATH=str(ROOT), SCRAPY_SETTINGS_MODULE="tests.native_settings"),
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_native_scrapy_crawl_uses_pipeline_and_exports_serializable_batches(tmp_path):
    result = native_crawl(tmp_path)
    assert result.returncode == 0, result.stderr
    store = Store(tmp_path / "data/dnrrvp.sqlite3")
    assert store.summary()["complete"] and store.summary()["records"] == 32
    assert audit(store)["passed"]
    batches = [json.loads(line) for line in (tmp_path / "batches.jsonl").read_text().splitlines()]
    assert len(batches) == 2
    assert all(batch["kind"] == "page" and len(batch["data"]["items"]) == 16 for batch in batches)
    assert all("_completion" not in batch for batch in batches)
    with (tmp_path / "data/crawl.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_native_scrapy_cannot_share_a_locked_session(tmp_path):
    (tmp_path / "data").mkdir()
    with (tmp_path / "data/crawl.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = native_crawl(tmp_path)
    assert result.returncode != 0
    assert "Another DN crawler" in result.stderr
    assert not (tmp_path / "server-state.json").exists()


def test_pipeline_acknowledges_rejected_page_without_committing_checkpoint(tmp_path):
    store = Store(tmp_path / "test.db")
    store.catalog("", [{"ma": "10100", "ten": "Parent"}])
    store.catalog("10100", [{"ma": "10101", "ten": "Child"}])
    store.plan(50)
    task = store.tasks()[0]
    parsed = {"page": 2, "records": 16, "total": 1, "items": [], "next_page": None}

    async def check():
        item = DnrrvpItem(kind="page", task=task, data=parsed, raw_path="unused", session="test")
        pipeline = DnrrvpPipeline.from_crawler(SimpleNamespace(spider=SimpleNamespace(store=store)))
        assert pipeline.process_item(item) is item
        with pytest.raises(ValueError, match="checkpoint_mismatch"):
            await asyncio.wait_for(item.persisted(), timeout=1)
        assert item["persistence_error"] == "checkpoint_mismatch"

    asyncio.run(check())
    assert store.summary()["records"] == 0
    assert store.tasks()[0]["next_page"] == 1
