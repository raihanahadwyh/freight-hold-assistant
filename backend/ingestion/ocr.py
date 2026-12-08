"""OCR for scanned PDF pages with orientation detection, deskew and confidence.

Raw OCR text can contain personal data, so the cache is encrypted at rest with the
vault key and lives in the gitignored VAR_DIR. Only the privacy gateway's masked
output leaves this module's callers.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pymupdf
import pytesseract
from pytesseract import Output

from backend.core.config import get_settings
from backend.ingestion import image_processor as ip

OCR_VERSION = "ocr-v3"
TESS_CONFIG = "--oem 1 --psm 6"


@dataclass
class OcrPage:
    page_no: int
    text: str
    confidence: float
    rotation: int = 0
    skew: float = 0.0
    words: int = 0
    method: str = OCR_VERSION
    notes: list[str] = field(default_factory=list)


def page_image(page: pymupdf.Page) -> np.ndarray:
    """Prefer the embedded scan at native resolution; fall back to rendering at 300 dpi."""
    imgs = page.get_images(full=True)
    if len(imgs) == 1:
        try:
            pix = pymupdf.Pixmap(page.parent, imgs[0][0])
            if pix.n - pix.alpha >= 4:  # CMYK
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n)
            if page.rotation:
                arr = ip.rotate90(arr, page.rotation)
            return arr.copy()
        except Exception:
            pass
    pix = page.get_pixmap(dpi=300)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n).copy()


def _ocr_with_conf(gray: np.ndarray) -> tuple[str, float, int]:
    data = pytesseract.image_to_data(gray, lang="eng", config=TESS_CONFIG, output_type=Output.DICT)
    confs = [float(c) for c, t in zip(data["conf"], data["text"]) if t.strip() and float(c) >= 0]
    words = len(confs)
    conf = float(np.mean(confs)) if confs else 0.0
    text = pytesseract.image_to_string(gray, lang="eng", config=TESS_CONFIG)
    return text, conf, words


def _quick_score(gray: np.ndarray) -> float:
    """Cheap orientation score: number of confident dictionary-like words on a downscaled copy."""
    small = ip.cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=ip.cv2.INTER_AREA)
    data = pytesseract.image_to_data(small, lang="eng", config="--oem 1 --psm 6", output_type=Output.DICT)
    good = [t for c, t in zip(data["conf"], data["text"])
            if t.strip() and float(c) > 60 and re.search(r"[A-Za-z]{3,}", t)]
    return float(len(good))


def detect_orientation(gray: np.ndarray) -> int:
    """Return clockwise rotation (0/90/180/270) needed to make text upright."""
    try:
        osd = pytesseract.image_to_osd(gray, config="--psm 0 -c min_characters_to_try=10")
        rot = int(re.search(r"Rotate: (\d+)", osd).group(1))
        conf = float(re.search(r"Orientation confidence: ([\d.]+)", osd).group(1))
        if conf >= 2.0:
            return rot
    except Exception:
        pass
    # Fallback: try all four orientations and keep the best-scoring one.
    scores = {r: _quick_score(ip.rotate90(gray, r)) for r in (0, 90, 180, 270)}
    best = max(scores, key=scores.get)
    return best if scores[best] > scores[0] * 1.3 + 2 else 0


LOW_CONFIDENCE = 60.0


def ocr_image(img: np.ndarray, page_no: int = 1) -> OcrPage:
    base = ip.crop_dark_border(ip.flatten_background(ip.upscale(ip.to_gray(img))))
    rot = detect_orientation(base)
    if rot:
        base = ip.rotate90(base, rot)
    skew = ip.estimate_skew(base)
    base = ip.rotate(base, skew)
    text, conf, words = _ocr_with_conf(ip.denoise(base))
    notes = []
    if conf < 75:
        # Faint / tiny scans: try alternative preprocessing and keep the most confident.
        for name, variant in (("no_denoise", ip.cv2.GaussianBlur(base, (3, 3), 0)),
                              ("binarized", ip.binarize(ip.denoise(base)))):
            t2, c2, w2 = _ocr_with_conf(variant)
            if w2 >= 5 and c2 > conf:
                text, conf, words = t2, c2, w2
                notes.append(f"retry:{name}")
    if conf < LOW_CONFIDENCE:
        notes.append("low_confidence")
    return OcrPage(page_no=page_no, text=text, confidence=round(conf, 1), rotation=rot,
                   skew=round(skew, 2), words=words, notes=notes)


# ---------- encrypted cache ----------

def _fernet():
    from cryptography.fernet import Fernet

    key = get_settings().token_vault_key
    if not key:
        raise RuntimeError("TOKEN_VAULT_KEY is not set; refusing to cache OCR text unencrypted")
    return Fernet(key.encode())


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _cache_path(sha: str) -> Path:
    d = get_settings().ocr_cache_dir
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{sha}.{OCR_VERSION}.enc"


def load_cached(sha: str) -> list[OcrPage] | None:
    p = _cache_path(sha)
    if not p.exists():
        return None
    data = json.loads(_fernet().decrypt(p.read_bytes()))
    return [OcrPage(**d) for d in data]


def save_cache(sha: str, pages: list[OcrPage]) -> None:
    blob = json.dumps([asdict(p) for p in pages]).encode()
    _cache_path(sha).write_bytes(_fernet().encrypt(blob))


def ocr_pdf(path: Path, use_cache: bool = True) -> list[OcrPage]:
    sha = file_sha256(path)
    if use_cache:
        cached = load_cached(sha)
        if cached is not None:
            return cached
    doc = pymupdf.open(path)
    pages = [ocr_image(page_image(p), i + 1) for i, p in enumerate(doc)]
    save_cache(sha, pages)
    return pages


def ocr_pdf_worker(path_str: str) -> tuple[str, int, float]:
    """Process-pool entry point used by tools/ocr_all.py."""
    pages = ocr_pdf(Path(path_str))
    return path_str, len(pages), float(np.mean([p.confidence for p in pages]) if pages else 0)
