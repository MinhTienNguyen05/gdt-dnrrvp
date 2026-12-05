# Setting up the environment on a new machine

Choose the section for your operating system. Install Python, Git and Tesseract once;
`run.py` creates `.venv` itself and installs the project's Python libraries. The machine
needs Internet access to download libraries and access the website. Commands that install
system tools may require administrator rights. Do not run commands meant for other
operating systems.

## Windows — PowerShell

**WinGet (Microsoft App Installer) is required.** If it is not already installed, install App Installer through the Microsoft Store before running the following command:

```powershell
winget install --exact --id Python.Python.3.13
winget install --exact --id Git.Git
winget install --exact --id UB-Mannheim.TesseractOCR
```

Close and reopen PowerShell to apply the updated PATH. If Tesseract is not yet available in PATH, add its default installation directory to the current terminal session:

```powershell
$env:Path += ";C:\Program Files\Tesseract-OCR"
$env:PYTHONUTF8 = "1"
py -3.13 --version
git --version
tesseract --version
tesseract --list-langs
```

The available language list must include `eng`. If Tesseract is installed in a different location, replace the path above with the directory containing `tesseract.exe`. To make this configuration permanent, add that directory to the Windows `PATH` environment variable under Environment Variables.

If Tesseract is unavailable through WinGet, use the [UB Mannheim installer](https://github.com/UB-Mannheim/tesseract/wiki), which is recommended in the Tesseract documentation. Make sure to select the English language data during installation.

**Download the source code and run:**

```powershell
git clone https://github.com/MinhTienNguyen05/gdt-dnrrvp.git
cd gdt-dnrrvp
py -3.13 run.py
```

There is no need to activate the environment or change the execution policy to run this command.

## macOS — Terminal

**Homebrew is required.** If it is not already installed, follow the installation instructions on the [official Homebrew website](https://brew.sh/) and complete the step to add Homebrew to your PATH as prompted by the installer. Then:

```bash
brew install python@3.13 git tesseract
python3.13 --version
git --version
tesseract --version
tesseract --list-langs
git clone https://github.com/MinhTienNguyen05/gdt-dnrrvp.git
cd gdt-dnrrvp
python3.13 run.py
```

The list of available languages must include `eng`. If the shell cannot locate Python 3.13, use `$(brew --prefix python@3.13)/bin/python3.13` instead of `python3.13`.

## Ubuntu / Debian — Terminal

Install Git, Tesseract, and the English language data using `apt`. Use `uv` to install Python 3.13 without replacing the system Python (as some distributions do not provide Python 3.13 packages by default):

```bash
sudo apt update
sudo apt install -y git curl ca-certificates tesseract-ocr tesseract-ocr-eng
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
uv python install 3.13
uv python find 3.13
git --version
tesseract --version
tesseract --list-langs
git clone https://github.com/MinhTienNguyen05/gdt-dnrrvp.git
cd gdt-dnrrvp
uv run --python 3.13 --no-project run.py
```

If Python 3.13 and the `venv` module are already installed, you can run `python3.13 run.py` directly and skip `uv`.

If the `venv` module is missing, install the `python3.13-venv` package from the system repository that provides Python 3.13. Note that `python3-venv` is intended for the distribution's default Python version.

## Installing libraries manually or developing code

This section is not needed if you only use `run.py`. On macOS/Linux with Python 3.13:

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip check
.venv/bin/python -m scrapy list
.venv/bin/python -m pytest -q -p no:cacheprovider
```

Windows:

```powershell
py -3.13 -m venv .venv
$env:PYTHONUTF8 = "1"
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pip check
.venv\Scripts\python.exe -m scrapy list
.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

`requirements.txt` contains the libraries needed to run; `requirements-dev.txt` adds
testing and code-checking tools. Tesseract is a separate program and is not installed by pip.

## Running and handling CAPTCHA

Run the launcher command again in the same folder to continue from the checkpoint; do not
delete `data/` or `reports/` between runs. When finished, the Excel output is at
`data/dnrrvp.xlsx`.
OCR requires the `tesseract` command and the `eng` language pack. The Vietnamese language pack is not required because the CAPTCHA contains only Latin letters and digits.

Automatic recognition may still produce incorrect results or require the process to pause for manual input.

To type the code manually, add `--captcha-mode manual` to the run command, for example:

```powershell
py -3.13 run.py --captcha-mode manual
```

See `reports/captcha-pending.json`, open the image in the `image` field and write the code
into the specified `answer_file`. Do not fetch a new CAPTCHA while typing the code for the
old session. Instructions explaining states and retries are in [operations.md](operations.md).

## Tool installation documentation

- [Tesseract: Linux, macOS, Windows and PATH](https://github.com/tesseract-ocr/tessdoc/blob/main/Installation.md).
- [uv: installation](https://docs.astral.sh/uv/getting-started/installation/) and [installing Python](https://docs.astral.sh/uv/guides/install-python/).
- [Python for Windows](https://www.python.org/downloads/windows/) if you do not use WinGet.
