"""Bootstrap a local environment and run the primary DNRRVP workflow."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(
        description="Install dependencies, crawl DNRRVP, audit and export data/dnrrvp.xlsx."
    )
    parser.add_argument("--captcha-mode", choices=("auto", "manual"))
    parser.add_argument("--rows", type=int, choices=range(15, 51), default=50)
    args = parser.parse_args()
    if sys.version_info < (3, 13):
        parser.error("Python 3.13 or newer is required")

    root = Path(__file__).resolve().parent
    os.chdir(root)
    # This module uses only the standard library, even before dependencies exist.
    from dnrrvp import locking

    Path("data").mkdir(exist_ok=True)
    environment = dict(os.environ, PYTHONUTF8="1")
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    requirements = root / "requirements.txt"
    marker = root / ".venv" / ".dnrrvp-requirements"
    fingerprint = hashlib.sha256(requirements.read_bytes()).hexdigest()
    with open("data/setup.lock", "a") as lock:
        try:
            locking.flock(lock, locking.LOCK_EX | locking.LOCK_NB)
        except BlockingIOError:
            parser.error("Another launcher is setting up the environment; retry when it finishes")
        if not python.exists():
            print("Creating .venv ...", flush=True)
            venv.EnvBuilder(with_pip=True).create(root / ".venv")
        if not marker.exists() or marker.read_text() != fingerprint:
            print("Installing runtime dependencies ...", flush=True)
            subprocess.run(
                [str(python), "-m", "pip", "install", "-r", str(requirements)],
                env=environment,
                check=True,
            )
            marker.write_text(fingerprint)

    mode = args.captcha_mode or ("auto" if shutil.which("tesseract") else "manual")
    print(f"Running DNRRVP (CAPTCHA: {mode}). Output: data/dnrrvp.xlsx", flush=True)
    return subprocess.call(
        [
            str(python),
            "-m",
            "dnrrvp",
            "run-all",
            "--rows",
            str(args.rows),
            "--captcha-mode",
            mode,
            "--reports-first",
            "--repair-incomplete",
        ],
        env=environment,
    )


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        print(
            f"Dependency installation failed (exit {exc.returncode}); run again to retry.",
            file=sys.stderr,
        )
        raise SystemExit(exc.returncode) from None
    except KeyboardInterrupt:
        print("Stopped. Run again to resume from checkpoint.", file=sys.stderr)
        raise SystemExit(130) from None
