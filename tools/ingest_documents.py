"""Run the full shipment-data ingestion (exports, tracker, e-mails, PDFs/OCR).

Usage: python -m tools.ingest_documents
Prints only counts and warnings - never personal data.
"""
from __future__ import annotations

import json
import time

from backend.core.database import init_db
from backend.ingestion.pipeline import run_ingestion
from backend.privacy.detector import redact_for_log


def main():
    init_db()
    t0 = time.time()
    rep = run_ingestion()
    print(json.dumps({"seconds": round(time.time() - t0, 1), "counts": dict(rep.counts),
                      "masked_values": dict(rep.mask_counts)}, indent=2, default=str))
    print(f"{len(rep.warnings)} warnings (first 25, redacted):")
    for w in rep.warnings[:25]:
        print("  -", redact_for_log(str(w)))


if __name__ == "__main__":
    main()
