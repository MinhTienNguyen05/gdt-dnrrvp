# GDT DNRRVP Crawler

A Scrapy project that collects the list of **risky / violating businesses**
(Vietnamese: *doanh nghiệp rủi ro, vi phạm*, abbreviated **DNRRVP**) published on the
e-invoice lookup portal of the Vietnamese General Department of Taxation (GDT),
and exports it to Excel, CSV and JSONL.

## At a glance

| Item | Value |
| --- | --- |
| Source website | https://tracuuhoadon.gdt.gov.vn/dnrrvp.html |
| Data owner | General Department of Taxation of Vietnam |
| Language of the data | Vietnamese |
| Main command | `python run.py --captcha-mode manual` (run in the project root) |
| Requirements | Python 3.13 or newer, Internet access. Git is optional |
| CAPTCHA | Typed by you when the program asks (see [CAPTCHA](#captcha)) |
| **Main output** | `data/dnrrvp.xlsx` (one sheet named `rename`, 16 columns) |
| Full output | `data/records_all.csv`, `data/records_all.jsonl` |
| Checkpoint database | `data/dnrrvp.sqlite3` |
| Progress status | `reports/supervisor.json` |
| Logs | `data/logs/` |
| Page size | 50 rows by default (`--rows`, 15 to 50) |
| Request limit | 1,200 requests per hour by default, one request at a time |
| Resume after stopping | Run the same command again |
| Supported systems | Windows, macOS, Linux |

> **Before you run it:** you are responsible for checking that your use complies with
> the website's terms and applicable law. For bulk or regular access, consider asking
> the GDT for an official data source.

## 1. Install Python

**Windows (PowerShell)**

```powershell
winget install --exact --id Python.Python.3.13
```

Close and reopen PowerShell, then check:

```powershell
py -3.13 --version
```

**macOS** (with [Homebrew](https://brew.sh/))

```bash
brew install python@3.13
```

**Ubuntu / Debian** (with [uv](https://docs.astral.sh/uv/getting-started/installation/))

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

```bash
uv python install 3.13
```

Open a new terminal after installing uv if the `uv` command is not found.

## 2. Get the source code

```bash
git clone https://github.com/MinhTienNguyen05/gdt-dnrrvp.git
```

```bash
cd gdt-dnrrvp
```

Alternatively, unzip the archive you received and open a terminal in the folder that
contains `run.py`. All commands below run from that folder.

## 3. Run

| System | Command |
| --- | --- |
| Windows | `py -3.13 run.py --captcha-mode manual` |
| macOS | `python3.13 run.py --captcha-mode manual` |
| Linux with uv | `uv run --python 3.13 --no-project run.py --captcha-mode manual` |

The launcher:

1. Creates a local `.venv` and installs the Python libraries (first run, or when
   `requirements.txt` changes).
2. Goes through all tax authority units and saves progress as it goes.
3. Tries to recover missing results.
4. When the run completes, checks the saved data and exports the output files.

It does not install Python itself. A full run may take a long time and may need to be
restarted. No fixed row count or completion time is guaranteed.

## CAPTCHA

### Manual entry (documented method)

When the terminal shows a message starting with `CAPTCHA: open ...`, the program waits
for you. **Do not type the code into that terminal.**

1. Open `reports/captcha-pending.json`. It contains two paths:

   ```json
   {
     "image": "data/captcha/<id>.jpg",
     "answer_file": "data/captcha/<id>.txt"
   }
   ```

2. Open the `image` file and read the characters.
3. Create the `answer_file` text file, put **only the code** in it, and save.
4. The program reads it and continues.

To create the answer file from a second terminal, replace `<id>` and `CODE`.

macOS / Linux:

```bash
echo CODE > data/captcha/<id>.txt
```

Windows PowerShell:

```powershell
Set-Content -Path data\captcha\<id>.txt -Value CODE -Encoding ascii
```

Things to know:

- The program waits up to **900 seconds**. After that it pauses; run the same command
  again to continue.
- Always read the paths from `captcha-pending.json`; each new image has a new `<id>`.
- If a code is rejected, a new image is requested. After repeated rejections the
  program stops; run it again.

### About automatic mode

The code also has an OCR mode (`--captcha-mode auto`).

> **Important:** if you run `run.py` without `--captcha-mode` on a machine that has
> Tesseract installed, automatic mode is selected.

## Stop, resume and monitor

- Stop with **Ctrl+C** and wait for the process to exit.
- Run the same command again to resume from the checkpoint.
- Keep the `data/` and `reports/` folders. Deleting them loses your progress.
- Run only one crawler at a time. If it reports a lock, check for an old process.
- The program respects its request limit and server cooldowns, so it can appear idle.

| File | What it tells you |
| --- | --- |
| `reports/supervisor.json` | Current state and progress |
| `reports/coverage.json` | Completed and missing units |
| `reports/audit.json` | Result of the data check |
| `reports/captcha-pending.json` | CAPTCHA image and answer file |
| `data/logs/` | Detailed logs |

| State in `supervisor.json` | Meaning | What to do |
| --- | --- | --- |
| `running`, `starting`, `resume` | Work in progress | Wait |
| `cooldown` | Waiting for the request limit or server | Wait |
| `manual_input_required` | CAPTCHA not answered in time or rejected | Run again |
| `operator_required` | A problem needs attention | Check `data/logs/` |
| `complete` | Finished | Open the output |
| `complete_with_exceptions` | Finished, but some source data could not be retrieved | Check `reports/coverage.json` |

## Output

| File | Content |
| --- | --- |
| `data/dnrrvp.xlsx` | Excel file with the 16 business columns |
| `data/records_all.csv` | All source fields plus crawl metadata |
| `data/records_all.jsonl` | One record per line; source fields are in `payload` |
| `data/export-manifest.json` | Row counts, paths and SHA-256 checksums |

Excel columns (headers are Vietnamese with the English name in brackets):

| Column | English name | Source field |
| --- | --- | --- |
| A | Tax authority ID | `cqt_id` |
| B | Subject | `doi_tuong` |
| C | Taxpayer address | `dtnt_dchi` |
| D | Taxpayer name | `dtnt_ten` |
| E | Tax ID | `dtnt_tin` |
| F | Tax ID and name | `dtnt_tin_ten` |
| G | Note | `ghi_chu` |
| H | Tax authority code | `ma_cqt` |
| I | Use termination date | `ngay_dung_su_dung` |
| J | Decision date | `ngay_quyetdinh` |
| K | Notice date | `ngay_thong_bao` |
| L | Search information (technical flag) | `search` |
| M | Decision number | `so_qdinh` |
| N | Tax authority name | `ten_cqt` |
| O | Head of authority | `thu_truong` |
| P | Report status | `tthai_bcao` |

Notes:

- Tax IDs are stored as text, so leading zeros are kept.
- Dates are kept as the source text.
- One business can appear in several rows. Do not remove duplicates by Tax ID alone.
- Rows marked `record_completeness=report_only` in CSV/JSONL lack some fields.
- An export is a snapshot and can be incomplete if the crawl has not finished.

## Other commands

Run these after the first launch has created `.venv`. On Windows, replace
`.venv/bin/python` with `.venv\Scripts\python.exe`.

Show saved progress:

```bash
.venv/bin/python -m dnrrvp report
```

Check the saved data:

```bash
.venv/bin/python -m dnrrvp audit
```

Rebuild the output files from the database (close Excel first on Windows):

```bash
.venv/bin/python -m dnrrvp export
```

Crawl a single province-level tax authority (example: `10100`):

```bash
.venv/bin/python -m dnrrvp crawl --parent 10100 --captcha-mode manual
```

## Troubleshooting

| Problem | Solution |
| --- | --- |
| `Python 3.13 or newer is required` | Use the command for your system in [Run](#3-run) |
| `Dependency installation failed` | Check your Internet connection and run again |
| `A crawl supervisor is already running` | Stop the other process first |
| Vietnamese text errors on Windows | Run `$env:PYTHONUTF8 = "1"`, then retry |
| Website unreachable | Check that the source website opens in your browser |

## Development

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest -q -p no:cacheprovider
```

```bash
.venv/bin/python -m ruff check run.py dnrrvp tests
```

Tests use simulated data and a simulated server; they do not verify the live website.

| Path | Purpose |
| --- | --- |
| `run.py` | Launcher |
| `dnrrvp/spiders/` | Crawlers |
| `dnrrvp/storage.py`, `dnrrvp/operations.py` | Checkpoint, audit, export |
| `dnrrvp/excel.py` | Excel layout |
| `dnrrvp/portal/` | Optional lookups for other portal menus |

Do not commit `data/`, `reports/`, `.venv/`, cookies or tokens.

## Further documentation

- [Environment setup](docs/setup.md)
- [Operations, recovery and optional lookups](docs/operations.md)
- [Data formats](docs/data-format.md)
