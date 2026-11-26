import errno
import json
import socket
import ssl

import pytest
from scrapy.exceptions import (
    CannotResolveHostError,
    DecompressionError,
    DownloadCancelledError,
    DownloadConnectionRefusedError,
    DownloadFailedError,
    DownloadTimeoutError,
    ResponseDataLossError,
    UnsupportedURLSchemeError,
)
from twisted.internet.error import ConnectionDone, ConnectionLost
from twisted.python.failure import Failure
from twisted.web.client import ResponseFailed, ResponseNeverReceived

from dnrrvp.operations import audit
from dnrrvp.resilience import classify_failure, restart_policy
from dnrrvp.storage import Store
from tests.test_dnrrvp import save, seeded
from tests.test_integration import run


def wrapped(cause):
    error = DownloadFailedError("transport failed")
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    "error",
    [
        DownloadFailedError(),
        DownloadTimeoutError(),
        DownloadConnectionRefusedError(),
        CannotResolveHostError(),
        ResponseDataLossError(),
        DecompressionError(),
        ConnectionLost(),
        ConnectionDone(),
        ConnectionResetError(),
        BrokenPipeError(),
        ConnectionAbortedError(),
        socket.gaierror(),
        OSError(errno.ENETUNREACH, "network unreachable"),
        ResponseFailed([Failure(ConnectionLost())]),
        ResponseNeverReceived([Failure(ConnectionLost())]),
        wrapped(ResponseFailed([Failure(ConnectionLost())])),
    ],
)
def test_transport_failure_families_are_recoverable(error):
    classified = classify_failure(error)
    assert classified["transient"] and classified["reason"] == "network_retry"


def test_nested_failure_diagnostics_include_actual_connection_loss():
    result = classify_failure(wrapped(ResponseFailed([Failure(ConnectionLost())])))
    assert any(x.endswith("DownloadFailedError") for x in result["chain"])
    assert any(x.endswith("ResponseFailed") for x in result["chain"])
    assert any(x.endswith("ConnectionLost") for x in result["chain"])


def test_future_subclass_does_not_need_another_name_whitelist_entry():
    class FutureTransportError(DownloadFailedError):
        pass

    assert classify_failure(FutureTransportError())["transient"]


@pytest.mark.parametrize(
    "error",
    [
        DownloadCancelledError(),
        KeyboardInterrupt(),
        SystemExit(),
        ssl.SSLCertVerificationError(),
        wrapped(ssl.SSLCertVerificationError()),
        wrapped(
            ResponseFailed([Failure(ConnectionLost()), Failure(ssl.SSLCertVerificationError())])
        ),
        ValueError(),
        SyntaxError(),
        PermissionError(),
        UnsupportedURLSchemeError(),
    ],
)
def test_cancel_certificate_and_programming_failures_do_not_auto_retry(error):
    assert not classify_failure(error)["transient"]


def test_exception_cycles_cannot_hang_failure_classifier():
    error = DownloadFailedError()
    error.__cause__ = error
    assert len(classify_failure(error)["chain"]) == 1


@pytest.mark.parametrize("kind", ["download_failed", "refused", "data_loss", "503"])
def test_failure_after_consumed_post_recovers_cookie_token_and_checkpoint(tmp_path, kind):
    failed = run(tmp_path, timeout=True, failure_kind=kind, rows=50)
    assert failed.returncode == 3, failed.stderr
    stats = json.loads((tmp_path / "reports/crawl-stats.json").read_text())
    assert stats["reason"] == ("server_cooldown" if kind == "503" else "network_retry")
    store = Store(tmp_path / "data/dnrrvp.sqlite3")
    assert store.summary()["records"] == 0
    task = store.db.execute("SELECT * FROM tasks WHERE id='10100/10100'").fetchone()
    assert task["next_page"] == 1
    server = json.loads((tmp_path / "server-state.json").read_text())
    assert server["consumed"]
    if kind == "download_failed":
        event = json.loads(
            store.db.execute(
                "SELECT detail FROM events WHERE kind='request_failed' ORDER BY id DESC LIMIT 1"
            ).fetchone()[0]
        )
        assert any(x.endswith("ConnectionLost") for x in event["chain"])
    # Simulate expiry only in this offline fixture's private database.
    with store.db:
        store.db.execute("UPDATE traffic_state SET until=0")
    resumed = run(tmp_path, timeout=True, failure_kind=kind, rows=50)
    assert resumed.returncode == 0, resumed.stderr
    assert store.summary()["complete"] and store.summary()["records"] == 32
    assert audit(store)["passed"]


def test_retry_round_preserves_pages_and_completed_units(tmp_path):
    store = seeded(tmp_path)
    task = store.tasks()[0]
    save(store, task, tmp_path, 1)
    save(store, task, tmp_path, 2)
    failed = store.tasks()[0]
    store.defer(failed, "DownloadFailedError")
    with store.db:
        store.db.execute(
            "UPDATE tasks SET status='blocked',attempts=3,retry_at=0 WHERE id=?", (failed["id"],)
        )
    pages = list(map(tuple, store.db.execute("SELECT * FROM pages")))
    records = list(map(tuple, store.db.execute("SELECT * FROM items")))
    assert store.requeue_failed() == 1
    assert list(map(tuple, store.db.execute("SELECT * FROM pages"))) == pages
    assert list(map(tuple, store.db.execute("SELECT * FROM items"))) == records
    assert store.summary()["tasks"] == {"complete": 1, "retry": 1}
    reset = store.db.execute("SELECT * FROM tasks WHERE id=?", (failed["id"],)).fetchone()
    assert reset["attempts"] == 0 and reset["next_page"] == 1


def test_scheduler_interleaves_failed_and_new_units_without_starvation(tmp_path):
    store = Store(tmp_path / "queue.db")
    store.catalog("", [{"ma": "10100", "ten": "Parent"}])
    store.catalog("10100", [{"ma": str(i), "ten": str(i)} for i in range(12)])
    store.plan(50)
    all_tasks = store.tasks()
    for task in all_tasks[:3]:
        with store.db:
            store.db.execute(
                "UPDATE tasks SET status='retry',error='null_result_rows',attempts=1 WHERE id=?",
                (task["id"],),
            )
    ready = store.tasks()
    assert all(x["status"] == "pending" for x in ready[:3])
    assert ready[3]["status"] == "retry"
    assert ready[7]["status"] == "retry"
    assert len({x["id"] for x in ready}) == 12
    with store.db:
        store.db.execute(
            "UPDATE tasks SET error='DownloadFailedError' WHERE id=?", (all_tasks[0]["id"],)
        )
    assert store.tasks()[0]["id"] == all_tasks[0]["id"]


def test_legacy_download_failed_reason_is_supported_by_supervisor():
    from dnrrvp.runner import decision

    policy = restart_policy("DownloadFailedError", 2, 1, 100, {}, 1000)
    assert not policy["operator_required"]
    assert decision({"complete": False}, "DownloadFailedError", policy["until"], 1000) == "cooldown"
    assert decision({"complete": False}, "DownloadFailedError", policy["until"], 2000) == "resume"


def test_source_admin_error_defers_unit_and_continues_healthy_units(tmp_path):
    result = run(tmp_path, rows=50, failure_kind="source_html")
    assert result.returncode == 0, result.stderr
    store = Store(tmp_path / "data/dnrrvp.sqlite3")
    assert store.summary()["records"] == 16
    assert store.summary()["tasks"] == {"complete": 1, "retry": 1}
    failed = store.db.execute("SELECT * FROM tasks WHERE status='retry'").fetchone()
    assert failed["error"] == "source_error_html" and failed["next_page"] == 1
    assert failed["attempts"] == 1 and failed["retry_at"] > 0
    assert audit(store)["passed"]


def test_unknown_html_is_not_treated_as_the_known_source_error():
    from dnrrvp.parsing import source_error_page

    assert not source_error_page(b"<html>Access denied. Contact admin.</html>")
