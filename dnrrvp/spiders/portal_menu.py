"""Archive the portal's public menu destinations and export their visible data."""

import hashlib
import re
from pathlib import Path
from urllib.parse import urlsplit

import scrapy
from scrapy.exceptions import CloseSpider
from scrapy.http import HtmlResponse

from dnrrvp.files import atomic_bytes, atomic_json
from dnrrvp.storage import Store, now

HOME = "https://tracuuhoadon.gdt.gov.vn/dnrrvp.html"
HOSTS = ("tracuuhoadon.gdt.gov.vn", "laphoadon.gdt.gov.vn", "hotrohienthihddt.gdt.gov.vn")


def label(node):
    return node.xpath("normalize-space(string(.))").get()


def menu_targets(response):
    targets = {}
    for link in response.css("#menu a[href]"):
        href = link.attrib["href"].strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        url = response.urljoin(href)
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc not in HOSTS or url == HOME:
            continue
        ancestors = link.xpath("ancestor::li/a[1]")
        title = " / ".join(text for node in ancestors if (text := label(node)))
        targets.setdefault(url, set()).add(title)
    return {url: sorted(names) for url, names in targets.items()}


def table_data(table):
    rows = []
    for row in table.xpath("./tr|./thead/tr|./tbody/tr|./tfoot/tr"):
        cells = []
        for cell in row.xpath("./th|./td"):
            cells.append(
                {
                    "text": label(cell),
                    "tag": cell.root.tag,
                    "attributes": dict(cell.attrib),
                    "links": cell.css("a::attr(href)").getall(),
                }
            )
        if cells:
            rows.append(cells)
    return {"attributes": dict(table.attrib), "rows": rows}


def form_fields(response):
    fields = []
    for field in response.css("input, select, textarea"):
        kind = field.attrib.get("type", field.root.tag).lower()
        if kind in ("hidden", "password", "submit", "button", "reset", "image"):
            continue
        field_id = field.attrib.get("id")
        labels = response.xpath("//label[@for=$id]", id=field_id) if field_id else []
        field_label = " / ".join(label(node) for node in labels)
        if not field_label:
            cells = field.xpath("ancestor::tr[1]/td[1]")
            field_label = " ".join(
                " ".join(
                    cells.xpath(".//text()[not(ancestor::script or ancestor::style)]").getall()
                ).split()
            )
        fields.append(
            {
                "name": field.attrib.get("name") or field_id,
                "id": field_id,
                "type": kind,
                "label": field_label,
                "required": "required" in field.attrib,
                "visible_required_marker": "(*)" in field_label.replace(" ", ""),
                "options": [
                    {"value": opt.attrib.get("value"), "text": label(opt)}
                    for opt in field.css("option")
                ],
            }
        )
    return fields


def result_columns(response):
    """Read the grid definitions embedded in the portal's public HTML."""
    scripts = "\n".join(response.css("script::text").getall())
    definitions = {}
    names = {}
    for variable, key, value in re.findall(
        r'\b(\w+_colmodels_\w*)\.(name|jsonmap|hidden)\s*=\s*("[^"]*"|true|false)',
        scripts,
    ):
        definitions.setdefault(variable, {})[key] = (
            value[1:-1] if value.startswith('"') else value == "true"
        )
    for grid, title in re.findall(r'\b(\w+)_colnames\.push\(\s*"([^"]*)"\s*\)', scripts):
        names.setdefault(grid, []).append(title.strip())
    grids = {}
    for grid, variable in re.findall(r"\b(\w+)_colmodels\.push\(\s*(\w+)\s*\)", scripts):
        columns = grids.setdefault(grid, [])
        titles = names.get(grid, [])
        index = len(columns)
        columns.append(
            {
                "label": titles[index] if index < len(titles) else None,
                **definitions.get(variable, {}),
            }
        )
    return grids


class PortalMenuSpider(scrapy.Spider):
    name = "gdt_portal_menu"
    allowed_domains = list(HOSTS)
    custom_settings = {"DOWNLOAD_TIMEOUT": 18, "REDIRECT_ENABLED": False}

    def __init__(self, menu_file=None, output="data/portal_menu", **kwargs):
        super().__init__(**kwargs)
        self.store = Store()
        self.output = Path(output)
        self.menu_file = Path(menu_file) if menu_file else None
        self.targets = {}
        self.pages = {}

    async def start(self):
        if self.menu_file:
            snapshot = HtmlResponse(HOME, body=self.menu_file.read_bytes(), encoding="utf-8")
            for request in self.parse(snapshot):
                yield request
        else:
            yield scrapy.Request(HOME, callback=self.parse, errback=self.failed)

    def parse(self, response):
        self.targets = menu_targets(response)
        if not self.targets:
            raise CloseSpider("portal_menu_not_found")
        for url, names in self.targets.items():
            yield scrapy.Request(
                url,
                callback=self.parse_page,
                errback=self.failed,
                meta={"menu_url": url, "handle_httpstatus_all": True},
                cb_kwargs={"names": names},
            )

    def parse_page(self, response, names):
        url = response.meta["menu_url"]
        digest = hashlib.sha256(response.body).hexdigest()
        raw = self.output / "raw" / (digest + ".bin")
        atomic_bytes(raw, response.body)
        record = {
            "url": url,
            "menu": names,
            "http_status": response.status,
            "raw_path": str(raw),
            "sha256": digest,
            "redirect": response.headers.get(b"Location", b"").decode("latin-1") or None,
        }
        if isinstance(response, HtmlResponse):
            columns = result_columns(response)
            record.update(
                title=response.css("title::text").get(),
                fields=form_fields(response),
                result_columns=columns,
                initial_result_rows=sum(
                    len(
                        response.xpath("//table[@id=$id]//tr[td]", id=grid.removeprefix("options_"))
                    )
                    for grid in columns
                ),
                headings=[label(node) for node in response.css("h1,h2,h3")],
                tables=[
                    table_data(table)
                    for table in response.xpath('//table[not(ancestor::ul[@id="menu"])]')
                ],
            )
        self.pages[url] = record

    def failed(self, failure):
        url = failure.request.meta.get("menu_url", failure.request.url)
        self.pages[url] = {
            "url": url,
            "menu": self.targets.get(url, []),
            "error": getattr(failure.value, "reason", type(failure.value).__name__),
        }

    def closed(self, reason):
        atomic_json(self.output / "pages.json", list(self.pages.values()))
        atomic_json(
            self.output / "coverage.json",
            {
                "generated_at": now(),
                "reason": reason,
                "menu_snapshot": str(self.menu_file) if self.menu_file else None,
                "destinations": len(self.targets),
                "http_200": sum(p.get("http_status") == 200 for p in self.pages.values()),
                "pages_with_declared_result_columns": sum(
                    bool(p.get("result_columns")) for p in self.pages.values()
                ),
                "lookup_submissions": 0,
                "unavailable": [
                    {"url": p["url"], "error": p["error"]}
                    for p in self.pages.values()
                    if "error" in p
                ],
                "missing": sorted(self.targets.keys() - self.pages.keys()),
                "scope": "Public menu pages and their initial responses. Search result coverage is not inferred from form availability.",
            },
        )
        self.store.db.close()
