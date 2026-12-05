# Data format and relationships

The Excel workbook contains flattened columns. In JSONL, the source fields are inside
`payload`; query metadata is outside. Tax IDs keep their leading zeros.

## DNRRVP: `data/dnrrvp.xlsx`

The current sample workbook has one sheet named `rename`, with 48,913 data rows and 16
business columns. Column headers are written in Vietnamese with diacritics, with the
English name in brackets. The columns in order are: Mã cơ quan thuế (Tax authority ID),
Đối tượng (Subject), Địa chỉ đối tượng nộp thuế (Taxpayer address), Tên đối tượng nộp
thuế (Taxpayer name), Mã số thuế (Tax ID), Mã số thuế và tên (Tax ID and name), Ghi chú
(Note), Mã cơ quan thuế (Tax authority code), Ngày dừng sử dụng (Use termination date),
Ngày quyết định (Decision date), Ngày thông báo (Notice date), Thông tin tìm kiếm (Search
information), Số quyết định (Decision number), Tên cơ quan thuế (Tax authority name),
Thủ trưởng (Head of authority), Trạng thái báo cáo (Report status).

This is the presentation version for Excel; tax IDs are kept as text. The workbook has
only the selected business columns, without crawl metadata such as page, row order,
collection method, API completeness status or evidence path. Some empty values in the
source are still left empty. To see all source fields and completeness metadata, use the
files `records_all.csv` or `records_all.jsonl`.

Recreate it with `python -m dnrrvp export`. The command uses the same SQLite snapshot for
Excel and CSV/JSONL, and does not read an old workbook as a template. The row count changes
with the stored data; column labels and order are defined in `dnrrvp/excel.py`. This
synchronizes content and structure; it does not copy the old workbook's manual decorative
formatting.

| Excel column | Source field |
| --- | --- |
| A — Mã cơ quan thuế (Tax authority ID) | `cqt_id` |
| B — Đối tượng | `doi_tuong` |
| C — Địa chỉ đối tượng nộp thuế | `dtnt_dchi` |
| D — Tên đối tượng nộp thuế | `dtnt_ten` |
| E — Mã số thuế | `dtnt_tin` |
| F — Mã số thuế và tên | `dtnt_tin_ten` |
| G — Ghi chú | `ghi_chu` |
| H — Mã cơ quan thuế (Tax authority code) | `ma_cqt` |
| I — Ngày dừng sử dụng | `ngay_dung_su_dung` |
| J — Ngày quyết định | `ngay_quyetdinh` |
| K — Ngày thông báo | `ngay_thong_bao` |
| L — Thông tin tìm kiếm | `search` |
| M — Số quyết định | `so_qdinh` |
| N — Tên cơ quan thuế | `ten_cqt` |
| O — Thủ trưởng | `thu_truong` |
| P — Trạng thái báo cáo | `tthai_bcao` |

The labels reflect the sample file. `search` is a technical flag returned by the API, kept
to match the sample; `doi_tuong` keeps the source code and is not decoded. Dates are source
strings and are not automatically converted to Excel dates. Every row is kept as is,
including duplicate rows; one row does not necessarily correspond to one unique business.

## Full-structure export: `records_all.jsonl`

Each line is a JSON object with `source_*`, `payload`,
`record_completeness`, `missing_api_fields` and source evidence information.
The tax ID is at `payload.dtnt_tin`; the name is at `payload.dtnt_ten`.

`full_api` has all source keys, which does not mean every value is not `null`.
`report_only` is a row that is in Excel but for which not all API fields were retrieved.
`missing_api_fields` lists the missing fields: JSONL writes `null`, CSV leaves the cell empty.
Data is not filled in automatically based on names or other sources.

## Menu: `lookup_records.jsonl`

| Field | Meaning |
| --- | --- |
| `section` | Source form, for example `dmnhain`, `tbphtc`, `hgtsdtc` |
| `query` | Filters sent: tax ID, tax authority, date range |
| `source_page`, `source_ordinal` | Position in the source results |
| `payload` | All fields of the source record |

Depending on the form, the tax ID is at `payload.dtnt_tin` or `payload.tin`. `query.tin`
is the lookup input; in a tax authority form, it may be the tax authority's tax ID, and
must not be assumed to be a business tax ID in every kind of data.

## Detail pages: `lookup_details.json`

A JSON array; each element has `url`, `status`, `raw_path`, `sha256`, `data`,
`error`. Filter `status == "saved"` when using successfully saved content.

`data.tables` keeps table cells, attributes and links. `data.text` may still contain
JavaScript; so structured data should be preferred for analysis. `raw_path` is a local
evidence path, not a URL on the website.

## Detail rows: `lookup_detail_rows.jsonl`

Each line has `source_detail_url`, `source_api_url`, `source_page`,
`source_ordinal`, `payload`. Common source fields:

- `ach_ma`/`ach_mau`, `ach_ten`: printed document form and type.
- `kyhieu`: invoice/receipt symbol.
- `tu_so`, `den_so`, `soluong`: number range and quantity.
- `ngay_sdung`, `nin_tin`, `nin_ten`: date of use, printer's tax ID and name if available.

A row usually describes a number range, not a transaction with a buyer, goods and an
amount. Join `source_detail_url` with `lookup_details.json.url`; join back to the lookup
results using the notice ID and the version parameters in the URL.
A business has many notices, and each notice has many detail rows.

## Completeness level

`document_lookups.jsonl` contains the queries `invoice`, `receipt`, `invoice_batch`,
`receipt_batch`. Each line keeps `query`, `provenance`, `status`, `result` and `error`.
A single-lookup result keeps all labels/values/links in `result.fields`.
Inputs are taken from the issuing unit's tax ID and the published number range; the
printer's tax ID is not used. Choosing the first number of a range does not prove there was
a transaction using that document.

`saved` is a checked result that has data; `empty_result` is an empty single-lookup result
that has been rechecked. `unconfirmed_empty` in an Excel lookup means the file was sent but
it is not yet verified that the server read the input; it must not be counted as having data
for that group. The HTML/JSON responses and Excel files are kept in `document_raw/`, with
SHA-256 in the SQLite table `document_artifacts`.

Run `python -m dnrrvp coverage` to export a report of the current data groups/fields.
`field_dictionary.csv` distinguishes fields declared in the interface, the number of times
observed in actual data and the number of non-null values; missing fields are not filled in
automatically.

`lookup_coverage.json` distinguishes completed, pending and error. Tables that do not
publish a count/pagination have the status `coverage_unknown`: the response has been saved
but there is not enough evidence to conclude the table was fully retrieved.

`lookup_audit.json.passed == true` confirms the stored data matches the source evidence.
It does not replace coverage and does not prove the whole website has been crawled.
