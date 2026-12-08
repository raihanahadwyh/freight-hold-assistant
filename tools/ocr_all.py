"""Pre-compute OCR for every scanned shipment document (parallel, cached, encrypted).

Usage: python -m tools.ocr_all [--workers N] [--force]
"""
from __future__ import annotations

import argparse
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import pymupdf

from backend.core.config import get_settings
from backend.ingestion.ocr import ocr_pdf_worker


def needs_ocr(path) -> bool:
    doc = pymupdf.open(path)
    return any(len(p.get_text().strip()) < 20 for p in doc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    d = get_settings().exports_dir / "documents"
    files = [str(p) for p in sorted(d.glob("*.pdf")) if needs_ocr(p)]
    print(f"{len(files)} files need OCR")
    t0 = time.time()
    low = 0
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(ocr_pdf_worker, f) for f in files]
        for i, fut in enumerate(as_completed(futs), 1):
            path, n, conf = fut.result()
            low += conf < 60
            if i % 20 == 0:
                print(f"{i}/{len(files)} done ({time.time() - t0:.0f}s)", flush=True)
    print(f"finished {len(files)} files in {time.time() - t0:.0f}s; low-confidence files: {low}")


if __name__ == "__main__":
    main()
