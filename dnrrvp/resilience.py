"""Recoverable transport failures, without replaying consumed POST tokens."""

import errno
import socket
import ssl
from asyncio import CancelledError as AsyncCancelledError
from concurrent.futures import CancelledError as FutureCancelledError

from scrapy.exceptions import (
    CannotResolveHostError,
    DecompressionError,
    DownloadCancelledError,
    DownloadConnectionRefusedError,
    DownloadFailedError,
    DownloadTimeoutError,
    ResponseDataLossError,
)
from twisted.internet import error as tx_error
from twisted.internet.defer import CancelledError as TxCancelledError
from twisted.python.failure import Failure
from twisted.web.client import ResponseFailed, ResponseNeverReceived

TRANSIENT_REASONS = frozenset(
    {
        "DownloadTimeoutError",
        "TimeoutError",
        "TCPTimedOutError",
        "DNSLookupError",
        "CannotResolveHostError",
        "ConnectionLost",
        "ConnectionDone",
        "ConnectError",
        "ConnectionRefusedError",
        "ResponseNeverReceived",
        "ResponseFailed",
        "TunnelError",
        "network_retry",
        "DownloadFailedError",
        "DownloadConnectionRefusedError",
        "ResponseDataLossError",
        "DecompressionError",
        "ConnectionResetError",
        "BrokenPipeError",
        "ConnectionAbortedError",
    }
)

NETWORK_TYPES = (
    DownloadFailedError,
    DownloadTimeoutError,
    DownloadConnectionRefusedError,
    CannotResolveHostError,
    ResponseDataLossError,
    DecompressionError,
    TimeoutError,
    ConnectionError,
    tx_error.ConnectionLost,
    tx_error.ConnectionDone,
    tx_error.ConnectError,
    tx_error.DNSLookupError,
    tx_error.TimeoutError,
    tx_error.TCPTimedOutError,
    ResponseFailed,
    ResponseNeverReceived,
)
CANCEL_TYPES = (
    AsyncCancelledError,
    FutureCancelledError,
    TxCancelledError,
    DownloadCancelledError,
    KeyboardInterrupt,
    SystemExit,
)
CERTIFICATE_NAMES = {
    "CertificateError",
    "SSLCertVerificationError",
    "CertificateVerifyFailed",
    "VerificationError",
    "SimpleVerificationError",
    "HostnameMismatch",
    "DNSMismatch",
    "IPMismatch",
    "CertificateInvalid",
}
NETWORK_ERRNOS = {
    errno.ECONNRESET,
    errno.ECONNABORTED,
    errno.ECONNREFUSED,
    errno.ETIMEDOUT,
    errno.EHOSTUNREACH,
    errno.ENETUNREACH,
    errno.EPIPE,
    errno.ENETDOWN,
}


def failure_chain(error):
    """Traverse Python causes, Twisted Failure/reasons, and exception groups."""
    pending = [error]
    seen = set()
    chain = []
    while pending and len(seen) < 128:
        item = pending.pop(0)
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, Failure):
            pending.append(item.value)
            continue
        if not isinstance(item, BaseException):
            continue
        chain.append(item)
        pending.extend((item.__cause__, item.__context__))
        for name in ("reasons", "exceptions"):
            children = getattr(item, name, ())
            if isinstance(children, (list, tuple)):
                pending.extend(children)
    return chain


def classify_failure(error):
    chain = failure_chain(error)
    diagnostic = {"chain": [type(x).__module__ + "." + type(x).__qualname__ for x in chain]}
    if any(isinstance(x, CANCEL_TYPES) for x in chain):
        return {**diagnostic, "reason": "download_cancelled", "transient": False}
    if any(
        isinstance(x, ssl.SSLCertVerificationError) or type(x).__name__ in CERTIFICATE_NAMES
        for x in chain
    ):
        return {**diagnostic, "reason": "tls_verification_failed", "transient": False}
    if any(
        isinstance(x, NETWORK_TYPES)
        or isinstance(x, socket.gaierror)
        or isinstance(x, OSError)
        and x.errno in NETWORK_ERRNOS
        for x in chain
    ):
        return {**diagnostic, "reason": "network_retry", "transient": True}
    return {
        **diagnostic,
        "reason": type(chain[0]).__name__ if chain else type(error).__name__,
        "transient": False,
    }


def restart_policy(reason, return_code, error_count, progress, previous, clock):
    previous = previous or {}
    if reason not in TRANSIENT_REASONS:
        pause = reason in (
            "server_cooldown",
            "hourly_budget",
            "request_budget",
            "page_budget",
            "unit_retries_pending",
        )
        return {
            "operator_required": return_code not in (None, 0, 3) or bool(error_count and not pause),
            "failures": 0,
            "until": 0,
            "progress": progress,
        }
    failures = 1 if progress > previous.get("progress", -1) else previous.get("failures", 0) + 1
    return {
        "operator_required": failures > 5,
        "failures": failures,
        "until": clock + min(30 * 2 ** (failures - 1), 1800),
        "progress": progress,
    }
