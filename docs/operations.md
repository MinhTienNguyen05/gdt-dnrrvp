# Operating the DNRRVP crawler

The repository's main flow crawls the list of risky and violating businesses (DNRRVP).
The menu and document lookup flows in the later part are optional.
Run commands from the repository root; see [README](../README.md) for installation.
The commands to install Python, Git, OCR and check PATH are in [setup.md](setup.md).
The `.venv/bin/python` examples are for macOS/Linux. On Windows, use
`.venv\Scripts\python.exe` and set `$env:PYTHONUTF8 = "1"` in PowerShell.

## Main flow: crawling DNRRVP

**Simple command for a new machine:** `python run.py`.

The launcher automatically creates the environment, installs runtime dependencies, and executes `run-all --reports-first --repair-incomplete`. Once the process completes, or completes with documented exceptions, the supervisor performs an audit and then exports the results to Excel/CSV/JSONL.

Refer to the README for instructions on entering CAPTCHAs and OS-specific commands.

**Run the entire tax authority directory and automatically resume from the latest checkpoint:**

```sh
.venv/bin/python -m dnrrvp run-all --rows 50 --captcha-mode auto
```

To run once, limited to a province-level tax authority code:

```sh
.venv/bin/python -m scrapy crawl dnrrvp -a parent=10100 -a rows=50 -a captcha_mode=manual
```

`rows` accepts values from 15 to 50. The main data and checkpoint are in
`data/dnrrvp.sqlite3`; export CSV/JSONL with `export`, check consistency with
`audit`. This flow is the project's main crawler.

## Optional flows: menu and document lookups

## Running

### Inventory of menu items

Run `scrapy crawl gdt_portal_menu` to read the public pages linked from the lookup
portal's menu bar. Results are saved in `data/portal_menu/`, including original HTML,
HTML tables, form fields, result table columns declared in JavaScript and a status report
for each URL. Declared columns only describe the interface. Data returned after submitting
a form needs to be collected according to the scope and inputs of each lookup.

### Retrieving menu results using crawled tax IDs

`gdt_portal_lookup` reads tax IDs from API data and tax authorities from the existing
SQLite, and builds a queue for 11 search forms. It keeps a session separate from the
DNRRVP crawler, saves each page through the item pipeline, checks page/row counts, keeps
all source JSON keys, downloads the detail pages linked by the interface and continues from
the checkpoint.

```sh
.venv/bin/python -m scrapy crawl gdt_portal_lookup \
  -a date_from=01/01/1990 -a date_to=03/12/2026 \
  -a captcha_mode=auto -a captcha_wait=0
```

You can choose `-a sections=dmnhain,tbphtc` or `-a retry_errors=true` to retry failed
queries, at most three times. The page size is fixed at 20 so that resuming is safe.
The file `data/portal_menu/lookup_records.jsonl` keeps all fields in `payload`;
`lookup_details.json` keeps detail tables and links; `lookup_coverage.json` and
`lookup_audit.json` record progress and verification. `lookups.sqlite3` is the checkpoint.
`lookup_detail_rows.jsonl` contains rows additionally loaded through grids in detail pages,
such as `gettbphdtl.html`. Grids without a reliable count/pagination have their data kept
and are marked `coverage_unknown`, and are not assumed to be fully retrieved.
Access restrictions and CAPTCHA requirements still apply. Rerun the same command once the allowed continuation window becomes available

```sh
.venv/bin/python -m dnrrvp portal-run-all --date-to 03/12/2026
```

Add `--detach` to run in a separate background session, writing the supervisor log to
`data/logs/portal-supervisor.log`. The PID is written to
`data/portal_menu/runner.pid`; also check the process lock and new requests instead of
relying only on the `running` state still saved on disk.

The supervisor state is at `data/portal_menu/lookup_runner.json`. It stops when a CAPTCHA
needs human handling, access is denied or the audit fails.
Temporary network errors are recovered automatically from the checkpoint, with backoff and
at most five consecutive restarts when there is no progress. Error history is kept in
SQLite; the recovery state is in `lookup_restart.json`.
Detail pages and detail table APIs are loaded in batches of at most four independent
requests running in parallel, sharing the limit and cookies. Each response keeps its own
URL/page; the crawler waits for the whole batch to finish before changing form, token or
CAPTCHA. The POST search steps remain sequential. The three output files are exported with
the checkpoint and additionally updated after every 50 detail responses.
The default for the menu supervisor alone is 1,800 requests/hour, with a minimum download
interval of 2 seconds; it can be changed with `--requests-per-hour`. This is an internal
limit, not a limit published by the website. Rest periods requested by the server are still
observed. Within the same worker, a validated CAPTCHA is reused; pagination only gets a new
token and loads the next page, while empty results must still be revalidated.

A tax ID is not enough for the four single/batch document lookup forms: they also require
form number, symbol, document number or a document file. Unknown invoice numbers are not
probed. The date range and set of tax IDs are the finite scope of a collection run;
completing the queue does not prove every invoice or every business on the whole website
was retrieved.

### Checking document groups and fields

After the menu crawler has stopped and released its lock, you can run the four document
forms with inputs taken from the saved issuance ranges. The two spiders share the lock and
limit; do not run them at the same time, to avoid changing session state between sending a
file and reading the result.

```sh
.venv/bin/python -m scrapy crawl gdt_document_lookup -a per_kind=3 -a excel_format=xls -a captcha_mode=manual
.venv/bin/python -m dnrrvp coverage
```

The spider saves a checkpoint per query; running again continues the queries still
`pending`. Network errors keep the query pending for retry; it is not automatically turned
into success. `xls` is the default format; you can choose `xlsx` to check compatibility.
If a file upload returns empty while the single query has results, the status is
`unconfirmed_empty`; do not use that result to conclude the group was fully crawled.
The HTML/JSON report and CSV dictionary in `reports/` distinguish declared fields from
fields with real data. The report command reads an SQLite snapshot and does not affect the
crawler.

The `scrapy crawl` command saves to SQLite through the pipeline; to export individual
CSV/JSONL records:

```sh
.venv/bin/python -m dnrrvp export
```

You can use `-O batches.jsonl` to see the batched items the spider emits. This file has a
page-batch structure; the `data/records*.csv` and `data/records*.jsonl` files from the
`export` command have a per-record structure and include completeness level.

```sh
.venv/bin/python -m dnrrvp run-all --rows 50 --captcha-mode auto
```

`run-all` monitors a running process if there is one, and does not open a second crawler
sharing the session. When the hourly limit is used up, it waits until the recorded time and
continues with the saved cookie and token. It stops when a manually entered CAPTCHA is
needed, when access is denied or there is a data error to handle; it does not rotate IPs or
skip rest periods. It ends only when `complete=true` and the audit passes; then it exports
files automatically. The state is at `reports/supervisor.json`.
This is a continuously running process; it does not install cron or create a schedule in
another application.

To quickly recover tax authorities with missing or null API responses, use the Excel export button provided by the source website itself:

```sh
.venv/bin/python -m dnrrvp run-all --reports-first --rows 50 --captcha-mode auto
```

This run first sends one GET `/searchdnrrvp-report.html` for each unfinished unit, saves
the original ZIP/XLS with checksum and six data fields (the seventh column is the sequence
number). Each saved report is skipped on restart; network errors are still recovered by the
supervisor. At the end of the report run it audits, exports files, then automatically moves
on to the missing API queries.
Report format errors are recorded separately so the API checkpoint is not lost.

Excel may contain rows the API misses: in practice one unit was seen with 141 Excel rows,
while the API saved 135 rows and then returned `null`. This is supplementary data, does not
have all 27 API fields and does not by itself make the API unit `complete`.
`data/records_report.csv` and `data/records_report.jsonl` contain the Excel rows;
`matched_api_row` compares by the six displayed fields, does not match by representative
and must not be treated as a unique business identifier. SQLite stores continuously in
`report_results`/`report_items`, while exported files are snapshots.

In the API run, a unit that has failed before does not immediately repeat two more
query/validation rounds for the same `null` or pagination error: it keeps the data and
schedules a later round according to the retry limit. This reduces repeated requests while
keeping full checking intact.

### Recovering all API fields and reconciling with reports

```sh
.venv/bin/python -m dnrrvp run-all --reports-first --repair-incomplete --captcha-mode auto
```

Some units have an API count double the number of Excel rows, but the API data set already
matches the report. The status `reconciled` is only written when the **multiset** of the six
displayed fields matches completely (including occurrence counts), every API row has all 27
source keys, and there is report checksum evidence along with the full API payload. The
original counts and checkpoints are not edited to force a match. The audit rechecks both the
original responses and this evidence.
If several API rows have the same six displayed values but **different tax IDs**, Excel does
not have enough columns to tell them apart: each tax ID is still kept. This surplus is only
accepted when every report row is covered and each surplus row matches report values but
has a distinct tax ID; `additional_distinct_taxpayers` is clearly recorded in the
reconciliation event. Shortfalls are not accepted, and companies are not merged just
because names match.

Units that are really missing data are tried with windows of at most 50 rows, choosing the
window expected to cover the most missing Excel rows per request, preferring full windows.
Each window is recorded separately in `recovery_queries`;
new JSON records with all fields go to `recovery_items`, without overwriting old pages.
For recovering a failed tail specifically, sizes that divide the report row count are
preferred, and may drop to 1–14 rows (it has been verified that a 1-row query retrieved the
last row that was missed). This is a small read; it does not raise the maximum of 50 or
change the original page size.
A restart skips processed windows, gets a new token before POST and still keeps the limit.
Each unit is initialized with a page 1 query before jumping to the missing window, and
changes page to refresh the cache when changing size on the same page. After fixing the
cache flow, you can use `retry-cache-windows` while the worker/supervisor is stopped to open
one retry round for failed/empty windows that have not yielded new rows. Old responses are
moved to history with checksums; evidence is not deleted and the original checkpoint is not
reset.
Check the `ma_cqt` code of each row, not only the filters echoed in the response;
cached rows from the wrong unit are isolated and not counted in data or completeness
evidence. Ranges returning HTML errors are split progressively; a unit is moved to the end
of the queue after 20 requests so it does not hold up other units. Tried windows are saved
durably and are not replayed endlessly on restart.
`records.csv`/`records.jsonl` export both original API records and recovered API records,
with `source_rows`, `source_method` to identify the source. Do not treat Excel rows with
fewer fields as API records. `coverage.json` distinguishes `primary_records`,
`recovered_records`.

`complete=true` requires all 782 units to be in status `complete` or `reconciled`
and the audit to pass. If the finite windows still do not reconcile fully, the process
stops with a list of what is missing; it does not infer or fill in data not obtained from
the source.

For the remaining records that still encounter pagination errors, you can provide suggested tax identification numbers (TINs) to narrow down the query using the exact `mstNhaIn` field in the interface:

```sh
.venv/bin/python -m dnrrvp run-all --tax-hints data/recovery_tax_hints.json --captcha-mode auto --captcha-wait 0
```

The hint file contains `task_id`, `tax_id`, `source`. Hints from external sources are used
only for searching; addresses, names, statuses or other data fields are not copied into the
output. Only full JSON from the original API, for the correct unit, correct tax ID and
reconciled with the report, counts towards recovery. Windows with a tax ID filter are
stored separately with `tax_hint`, without duplicating keys or changing unfiltered search
windows. CSV records `source_method=tax_filter`.

Within the current workspace, you can also use the project's existing Python environment:

```sh
.venv/bin/python -m dnrrvp crawl --rows 50 --captcha-mode auto
```

Local OCR requires the Tesseract program with the `eng` language pack installed.

The default CAPTCHA code length is expected to be 6 characters, based on actual CAPTCHA validation results. You can change this using `--captcha-length`.

If OCR cannot confidently recognize the CAPTCHA, the crawler will wait for manual input for up to 900 seconds.

1. Open `reports/captcha-pending.json`.
2. Check the CAPTCHA image specified in the `image` field.
3. Enter the CAPTCHA code in the `answer_file`.

**Do not request another CAPTCHA while entering the code**, as a new image will replace the current session's CAPTCHA.

Additional options:
- `--captcha-mode manual`: Skip OCR and use manual CAPTCHA input.
- `--captcha-wait`: Adjust the CAPTCHA input timeout.

## Process

1. GET `/dnrrvp.html`: get `struts.token.name`, the corresponding token and cookie.
2. GET `/listdmcqt.html?cap=c`: catalog of province-level tax authorities.
3. GET `/listdmcqt.html?cap=cc&byma=true&cqt=...`: units of each province. The source
   currently also returns the province-level authority itself in this catalog, so the
   crawler keeps that unit too.
4. GET `/Captcha.jpg`, POST `/validcode.html`: get and check the code in the same cookie jar.
5. POST `/searchdnrrvpcqt.html`: send the unit filter, `page`, `rows`, CAPTCHA and token.
6. Save each row's JSON as is, with page, filters, HTML/JSON response and checksum.
7. GET `/getnewtoken.html` following the page's own JavaScript. Wait for the new token
   before performing the next POST; do not send multiple POSTs in parallel with the same token.

By default 50 rows/page is preferred for queries with no page saved yet. Only `--rows` in
the range **15–50** is accepted; 100 is not allowed. An unfinished query keeps the size
recorded in the database, even when a new run uses `--rows 50`.
Raising from 15 to 50 reduces the number of pages and token requests for units with a lot of
data; it does not increase concurrent requests. The current limit is 1,200 requests/hour.

The actual catalog of 64 provinces/cities and 782 units has been retrieved. This is the
number of planned queries, not the number of businesses collected.
`reports/coverage.json` is the current progress.

## Resuming and limits

Cookies and tokens are saved in `data/session.json` with file permission `0600`; do not
share or commit the `data/` folder. On restart, the crawler restores cookies and then gets a
new token before searching, because the previous POST may have consumed the token even
though the response was lost.
Expired sessions are revalidated; committed pages are not deleted or fetched again from the
start.

Only one request at a time, base delay of 1 second, AutoThrottle and a 30-second rest after
100 requests. The default limit of 1,200 requests/hour is persisted across runs. This is an
internal budget, not a limit published by the website; actual speed also depends on latency
and source errors. A lower level can be set with `--requests-per-hour 600`. HTTP 403,
`Request Rejected`, a long `Retry-After` or consecutive errors make the crawler stop and
record the rest period. Run again after the indicated time; do not restart to clear the
limit. `--max-requests` limits a run batch; 0 means no batch total limit, with the hourly
limit still kept.

```sh
# Verify a small scope; the remaining queries stay in unfinished status.
.venv/bin/python -m dnrrvp crawl --parent 10100 --max-pages 3 --rows 15
.venv/bin/python -m dnrrvp report
.venv/bin/python -m dnrrvp audit
.venv/bin/python -m dnrrvp export
```

Exit codes: 0 batch completed; 2 error to check; 3 paused due to budget, CAPTCHA
or rest period. Do not use code 0 to infer that everything was retrieved: the `complete`
field in the report is only true when the catalog is complete and all units have retrieved
all published pages/records.

### Timeouts and network errors

Timeout, `DownloadFailedError`, DNS errors, disconnected/refused connections and incomplete
download responses are classified by error type and the whole cause chain (including
`Twisted Failure` inside `ResponseFailed`), not only the outer class name.
Recoverable network errors are classified as `network_retry`, and do not make the
supervisor stop immediately in `operator_required` mode. The supervisor saves the error
count and retry time to `data/restart-state.json`, waits progressively longer, then starts
the worker with the saved cookie.
The worker always gets a new token before searching again, because a timed-out POST may
still have consumed the token. A POST is not replayed with an old token.

After at most 5 consecutive recovery rounds without progress, the supervisor stops for
inspection. A batch that adds data resets the error count. HTTP 403/401 and code errors
still stop; invalid TLS certificates and cancel commands are also not retried automatically.
HTTP 408/429/500/502/503/504/522/524 switch to rest and then token recovery;
recovery mode does not rotate IPs or skip `Retry-After`.

To open a limited retry round for `retry`/`blocked` units, while the worker is stopped:

```sh
.venv/bin/python -m dnrrvp retry-failed
.venv/bin/python -m dnrrvp run-all --rows 50 --captcha-mode auto
```

This command records the history of the retry round and resets the attempt count of failed
units but keeps checkpoints, data, completed units and rest times still in effect. Queries
interrupted by network errors are continued first; then three new units alternate with one
unit due for retry, so neither group is forgotten.

### Published record count does not match the returned data

A source response has been recorded with `records=14` but `list` had only 7 rows. The
crawler keeps these valid JSON rows with the original HTML/JSON, attaches the error
`reported_count_mismatch`, and keeps the checkpoint at that very page. It does not advance
the page to skip the possibly missing part, does not mark the query complete and does not
overwrite old data with a response that has fewer rows.
New units are prioritized before units that have failed many times.

When `records=0` and `list=null`, it is only considered a candidate empty result if the
response echoes the correct province/unit filter and contains no error. The crawler
refreshes the token, validates the CAPTCHA, then queries a second time. Only after two
consistent responses is completion with 0 records recorded; the first response and the
validation evidence are saved with SHA-256 for the audit to recheck.
`null` when the total record count is positive is still missing data and must not be turned
into 0.

### When a unit returns `list: null`

The crawler does not treat `null` as an empty list and does not advance the checkpoint. It
rechecks the token/CAPTCHA and retries the same page at most twice. If it still fails, the
unit is set to status `retry`, saved data is kept intact and a retry is scheduled after 15
minutes; the next failure waits 30 minutes. Other units continue to be collected in the same
session. After three batches without progress, the unit is isolated in status `blocked`.

An HTTP 200 error page with the source's own message “Có lỗi xảy ra… liên hệ admin”
(an error occurred… contact the admin) also has evidence saved and is scheduled for retry
per unit by this mechanism, even when the source declares the wrong encoding. Other unknown
HTML still stops for inspection.

If `page`, `records`, `total` do not match the saved page size
(`pagination_mismatch`), the crawler refreshes the token and checks the CAPTCHA, then
retries at most twice. If still wrong, only that unit is scheduled for retry according to
the limit above; other units continue. The total record count is not edited by guesswork,
the unfinished page size is not changed and the checkpoint is not advanced while the
response is not valid.

`run-all` waits until due when only units needing retry remain. If in the end some units are
still isolated, the report keeps `complete=false` and asks for inspection; it does not
announce that everything was retrieved. See `unfinished_units`, `next_unit_retry_at` in
`coverage.json`. The check results for the missing rows are in
`reports/full-json-recovery.json`.

## Data files

- `data/dnrrvp.xlsx`: the main Excel file, one sheet `rename`, 16 columns per the sample.
  `python -m dnrrvp export` recreates it from the same snapshot as CSV/JSONL and records
  SHA-256 in the manifest. The command does not need the old workbook and will replace the
  current Excel file.
- `data/dnrrvp.sqlite3`: catalog with all attributes, queries, checkpoints and records.
- `data/records.csv`, `data/records.jsonl`: every JSON field of the retrieved rows, with
  province tax authority, unit, page number and row position. Tax IDs are kept as strings.
- `data/records_all.csv`, `data/records_all.jsonl`: API version together with rows that are
  only in Excel, without double counting matched rows. `record_completeness=report_only`
  and `missing_api_fields` show which fields were not obtained from the API. Those fields
  have the value `null` in JSONL and an empty cell in CSV.
- `data/records_missing_api.csv`, `data/records_missing_api.jsonl`: only the rows without
  full API data, with the report response and the latest API error for checking/retrying.
- `data/catalog.jsonl`: catalog and all attributes returned by the source.
- `data/raw/`: original responses; may contain tokens, so store only locally with
  restricted permissions.
- `data/export-manifest.json`: export file generation and SHA-256.
- `reports/coverage.json`, `reports/audit.json`, `reports/crawl-stats.json`: coverage,
  integrity check and stop reason.

Do not deduplicate by tax ID alone: a business can have several decisions or statuses.
JSON fields are kept as is; values containing HTML are also preserved.
The scope is the lookup table of the specified page, not the whole invoice website.

## Testing

```sh
.venv/bin/python -m pytest -q
```

There are tests with a simulated server using mandatory cookies and one-time tokens: stop
right after POST, restart, keep the cookie, change the token and continue at the right page.
Other tests check rows limits, wrong pages, missing rows, changing total record counts,
checksums and the final record count of a query. Fake data is not counted in actual crawl
results.
