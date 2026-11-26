"""Local CAPTCHA OCR. OCR confidence is a heuristic, not server acceptance."""

import csv
import io
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Candidate:
    code: str
    votes: int
    confidence: float
    methods: list[str]


def read_tsv(tsv, length):
    words = []
    scores = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        text = (row.get("text") or "").strip()
        if not text:
            continue
        try:
            score = float(row.get("conf", "-1"))
        except (ValueError, TypeError):
            return None
        if score < 0:
            continue
        words.append(text)
        scores.append(score)
    code = "".join(words)
    if not re.fullmatch(r"[A-Za-z0-9]{" + str(length) + "}", code):
        return None
    return code, min(scores)


def variants(image_path):
    from PIL import Image, ImageOps

    with Image.open(image_path) as source:
        source.load()
        rgba = source.convert("RGBA")
    # GDT serves black characters on transparency. Composite before grayscale.
    canvas = Image.new("RGBA", rgba.size, "white")
    canvas.alpha_composite(rgba)
    rgb = canvas.convert("RGB")
    gray = ImageOps.grayscale(rgb)
    if gray.getpixel((0, 0)) < 100:
        gray = ImageOps.invert(gray)
    box = ImageOps.invert(gray).point(lambda p: 255 if p > 35 else 0).getbbox()
    if box:
        gray = gray.crop(box)
    large = gray.resize((gray.width * 4, gray.height * 4), Image.Resampling.LANCZOS)
    yield "gray", ImageOps.expand(large, border=20, fill=255)
    for threshold in (80, 140, 200):
        binary = large.point(lambda p, t=threshold: 255 if p >= t else 0)
        yield f"threshold-{threshold}", ImageOps.expand(binary, border=20, fill=255)


def rank(observations):
    grouped = defaultdict(list)
    for code, confidence, method in observations:
        grouped[code].append((confidence, method))
    candidates = [
        Candidate(
            code,
            len(values),
            round(sum(v[0] for v in values) / len(values), 2),
            [v[1] for v in values],
        )
        for code, values in grouped.items()
    ]
    return sorted(candidates, key=lambda c: (-c.votes, -c.confidence, c.code))


def choose(candidates, min_confidence=40, min_votes=2):
    if not candidates:
        return None
    best = candidates[0]
    if best.confidence < min_confidence or best.votes < min_votes:
        return None
    # Tied vote counts with similar confidence are ambiguous; ask for a human.
    if (
        len(candidates) > 1
        and candidates[1].votes == best.votes
        and best.confidence - candidates[1].confidence < 10
    ):
        return None
    return best


def solve(image_path, length=5, min_confidence=40):
    if length < 1 or length > 16:
        raise ValueError("CAPTCHA length must be between 1 and 16")
    binary = shutil.which("tesseract")
    if not binary:
        raise RuntimeError("Tesseract is missing; install it or use --captcha-mode manual")
    observations = []
    errors = []
    with tempfile.TemporaryDirectory(prefix="dnrr-ocr-") as folder:
        for label, img in variants(image_path):
            path = Path(folder) / f"{label}.png"
            img.save(path)
            for psm in (7, 8, 13):
                command = [
                    binary,
                    str(path),
                    "stdout",
                    "-l",
                    "eng",
                    "--psm",
                    str(psm),
                    "-c",
                    "tessedit_char_whitelist=0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
                    "-c",
                    "load_system_dawg=0",
                    "-c",
                    "load_freq_dawg=0",
                    "tsv",
                ]
                try:
                    result = subprocess.run(
                        command, capture_output=True, text=True, timeout=5, check=True
                    )
                except (subprocess.SubprocessError, OSError) as exc:
                    errors.append(f"{label}/psm{psm}: {type(exc).__name__}")
                    continue
                parsed = read_tsv(result.stdout, length)
                if parsed:
                    observations.append((*parsed, f"{label}/psm{psm}"))
    candidates = rank(observations)
    selected = choose(candidates, min_confidence)
    return {
        "selected": selected.code if selected else None,
        "candidates": [asdict(c) for c in candidates],
        "errors": errors,
        "note": "Votes and Tesseract scores are heuristics; only the server confirms validity.",
    }
