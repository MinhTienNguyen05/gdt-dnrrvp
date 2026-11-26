"""Validate portal responses and extract declared detail links."""

import json
import math
import re
from datetime import datetime
from urllib.parse import urlencode, urlsplit

from dnrrvp.parsing import decode, fold, integer, source_error_page


def parse_grid(body, page, rows):
    if source_error_page(body):
        raise ValueError("source_error_html")
    value = decode(body.decode("utf-8"))
    errors = [
        value.get(k) for k in ("strMess", "actionErrors", "fieldErrors", "errors", "errorMessages")
    ]
    if any(errors):
        message = fold(json.dumps(errors, ensure_ascii=False))
        raise ValueError(
            "captcha_rejected"
            if "captcha" in message or "ma xac" in message
            else "source_validation_error"
        )
    if not all(k in value for k in ("page", "total", "records", "list")):
        raise ValueError("incomplete_result_schema")
    current, total, count = (integer(value[k]) for k in ("page", "total", "records"))
    items = value["list"]
    if count == 0:
        if page != 1 or current not in (0, 1) or total not in (0, 1) or items not in (None, []):
            raise ValueError("invalid_empty_result")
        return value, []
    if current != page or total != math.ceil(count / rows) or not 1 <= page <= total:
        raise ValueError("pagination_mismatch")
    if not isinstance(items, list) or any(not isinstance(r, dict) for r in items):
        raise ValueError("invalid_result_rows")
    if len(items) != min(rows, count - (page - 1) * rows):
        raise ValueError("unexpected_row_count")
    return value, items


def verify_scope(value, params):
    for key, expected in params.items():
        actual = value.get(key)
        if key in ("ngayTu", "ngayDen"):
            expected = datetime.strptime(expected, "%d/%m/%Y").date().isoformat()
            if isinstance(actual, str) and "/" in actual:
                actual = datetime.strptime(actual, "%d/%m/%Y").date().isoformat()
            elif isinstance(actual, str):
                actual = actual[:10]
        if actual is None or str(actual) != str(expected):
            raise ValueError("query_scope_mismatch:" + key)


def detail_urls(section, row):
    """Mirror the public grid's openDialog parameters, preserving original IDs."""
    if section.startswith("tbph"):
        keys = ("id", "lan_thaydoi", "dtnt_tin")
        if not all(row.get(k) is not None for k in keys):
            return []
        params = {"id": row["id"], "ltd": row["lan_thaydoi"], "dtnt_tin": row["dtnt_tin"]}
        if "blai" not in section and section != "tbphbdchinhlaitc":
            if row.get("loaitb_phanh") is None:
                return []
            params["loaitb_phanh"] = row["loaitb_phanh"]
        endpoint = (
            "viewtbphdchinhblai.html"
            if section == "tbphbdchinhlaitc"
            else "viewtbphblai.html"
            if "blai" in section
            else "viewtbph.html"
        )
        return [endpoint + "?" + urlencode(params)]
    if section == "dkphtc" and all(row.get(k) is not None for k in ("id", "lan_thaydoi")):
        return ["viewdkph.html?" + urlencode({"id": row["id"], "ltd": row["lan_thaydoi"]})]
    if section.startswith(("hgtsd", "tbkqhbl")):
        if not all(row.get(k) is not None for k in ("id", "cqtId", "lan_thaydoi", "tthai")):
            return []
        status = str(row["tthai"])
        kind = {"04": "mat", "03": "huy", "09": "botron", "16": "bangke", "15": "choban"}.get(
            status, "botron"
        )
        if section.endswith("cqt"):
            if status not in ("03", "04"):
                return []  # The public page has no destination for these statuses.
            endpoint = "view" + kind + ("Blai" if section.startswith("tbkqhbl") else "") + ".html"
        else:
            endpoint = "viewtbkqbl.html" if section.startswith("tbkqhbl") else "viewhgtsd.html"
        return [
            endpoint
            + "?"
            + urlencode(
                {
                    "loaiTbao": kind,
                    "id": row["id"],
                    "cqt_id": row["cqtId"],
                    "lan_thaydoi": row["lan_thaydoi"],
                    "kind": "cqt" if section.endswith("cqt") else "tc",
                    "tthai": status,
                }
            )
        ]
    return []


def declared_unpaginated_limit(text, url):
    """Row cap of a detail grid that the page loads once (``loadonce``) from ``url``.

    The server returns the whole list in one response for such grids and the
    browser pages it locally, so a response without page/total/records fields is
    complete as long as it holds fewer rows than the declared ``rowNum``.
    """
    wanted = url.replace("&amp;", "&").lstrip("/")
    for variable, raw in re.findall(r'\b(options_\w+)\.url\s*=\s*"([^"\n]+)"', text):
        if raw.replace("&amp;", "&").lstrip("/") != wanted:
            continue
        rows = re.search(re.escape(variable) + r"\.rowNum\s*=\s*(\d+)\s*;", text)
        once = re.search(re.escape(variable) + r"\.loadonce\s*=\s*true\s*;", text)
        if rows and once:
            return int(rows[1])
    return None


def detail_grids(text):
    """Only follow same-origin read endpoints explicitly declared by a grid."""
    found = []
    for variable, raw in re.findall(r'\b(options_\w+)\.url\s*=\s*"([^"\n]+)"', text):
        # JavaScript strings contain literal query separators: html.unescape
        # would incorrectly turn '&ltd=0' into '<d=0' via the legacy '&lt' entity.
        url = raw.replace("&amp;", "&")
        parts = urlsplit(url)
        if parts.netloc or parts.scheme or not re.fullmatch(r"/?get\w+dtl\w*\.html", parts.path):
            continue
        root = re.search(re.escape(variable) + r'\.jsonReader\.root\s*=\s*"(\w+)"', text)
        method = re.search(re.escape(variable) + r'\.mtype\s*=\s*"(\w+)"', text)
        if root:
            found.append((url.lstrip("/"), root[1], method[1].upper() if method else "GET"))
    return found
