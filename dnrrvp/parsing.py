import hashlib
import json
import math
import re
import unicodedata
from pathlib import Path

from parsel import Selector


def fold(text):
    return "".join(
        c
        for c in unicodedata.normalize("NFD", str(text).lower().replace("đ", "d"))
        if not unicodedata.combining(c)
    )


def source_error_page(body):
    # The site's error template declares UTF-8 but has also been sent as
    # Latin-1 with literal question marks in Vietnamese words.
    if not body.lstrip().startswith(b"<"):
        return False
    for encoding in ("utf-8", "latin1"):
        text = fold(
            Selector(text=body.decode(encoding, errors="replace"), type="html")
            .xpath("string(.)")
            .get()
        )
        if "admin" in text and "hay lien" in text and re.search(r"co l.i x.y ra", text):
            return True
    return False


def decode(body):
    if not body.strip():
        raise ValueError("blank_response")
    try:
        value = json.loads(body)
    except (ValueError, TypeError):
        text = fold(Selector(text=body).xpath("string(.)").get())
        if "captcha" in text or "ma xac" in text:
            raise ValueError("captcha_rejected")
        if "token" in text:
            raise ValueError("token_rejected")
        raise ValueError("unexpected_html")
    if not isinstance(value, dict):
        raise ValueError("unexpected_json")
    return value


def catalog(body):
    value = decode(body)
    rows = value.get("listCqts")
    if not isinstance(rows, list):
        raise ValueError("catalog_list_missing")
    if any(not isinstance(x, dict) or not x.get("ma") or not x.get("ten") for x in rows):
        raise ValueError("catalog_row_invalid")
    if len({str(x["ma"]) for x in rows}) != len(rows):
        raise ValueError("duplicate_catalog_code")
    return rows


def integer(value):
    if isinstance(value, bool) or not re.fullmatch(r"\d+", str(value)):
        raise ValueError("invalid_pagination_integer")
    return int(value)


def empty_scope(value, scope):
    if not scope:
        return False
    parent, child = scope
    params = value.get("paramSearch") or {}
    return (
        str(value.get("idCqtCapTren")) == str(parent)
        and str(value.get("idCqtQuanLy")) == str(child)
        and str(params.get("cqtCuc")) == str(parent)
        and str(params.get("cqtQl")) == str(child)
        and not any(
            value.get(k)
            for k in (
                "actionErrors",
                "actionMessages",
                "errorMessages",
                "fieldErrors",
                "errors",
                "strMess",
            )
        )
    )


def results(body, page, rows, scope=None, allow_short=False):
    value = decode(body)
    if not all(k in value for k in ("page", "total", "records", "list")):
        text = fold(json.dumps(value, ensure_ascii=False))
        if "captcha" in text or "ma xac" in text:
            raise ValueError("captcha_rejected")
        if "token" in text:
            raise ValueError("token_rejected")
        raise ValueError("incomplete_result_schema")
    current, total, records = (integer(value[k]) for k in ("page", "total", "records"))
    items = value["list"]
    empty_candidate = items is None and records == 0 and empty_scope(value, scope)
    if empty_candidate:
        items = []
    if items is None and records > 0:
        raise ValueError("null_result_rows")
    if not isinstance(items, list) or any(not isinstance(x, dict) for x in items):
        raise ValueError("invalid_result_rows")
    if records == 0:
        if page != 1 or items or total not in (0, 1) or current not in (0, 1):
            raise ValueError("invalid_empty_result")
    else:
        if current != page or total != math.ceil(records / rows) or not 1 <= page <= total:
            raise ValueError("pagination_mismatch")
        expected = min(rows, records - (page - 1) * rows)
        if len(items) != expected and (not allow_short or not 0 < len(items) <= expected):
            raise ValueError("unexpected_row_count")
        if any("dtnt_tin_ten" not in item for item in items):
            raise ValueError("result_columns_missing")
    return {
        "page": page,
        "total": total,
        "records": records,
        "items": items,
        "next_page": page + 1 if records and page < total else None,
        "empty_candidate": empty_candidate,
        "count_mismatch": bool(records and len(items) != min(rows, records - (page - 1) * rows)),
    }


def verify_empty(proof, task, current_body):
    if not isinstance(proof, dict) or set(proof) != {"witness", "authentication"}:
        raise ValueError("empty_result_not_confirmed")
    values = {}
    for kind, artifact in proof.items():
        raw = Path(artifact["path"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != artifact["sha256"]:
            raise ValueError("empty_proof_checksum_mismatch")
        values[kind] = decode(raw.decode())
    current = results(current_body, 1, task["rows"], (task["parent"], task["child"]))
    witness = results(
        json.dumps(values["witness"]), 1, task["rows"], (task["parent"], task["child"])
    )
    authentication = values["authentication"]
    if not (
        current["empty_candidate"]
        and witness["empty_candidate"]
        and authentication.get("captchaCode")
        and "strMess" in authentication
        and not authentication["strMess"]
        and not any(
            authentication.get(k)
            for k in ("actionErrors", "errorMessages", "errors", "fieldErrors")
        )
    ):
        raise ValueError("empty_result_not_confirmed")
