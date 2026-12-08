"""Create the database schema (tables, pgvector extension, vault schema, FTS index).

Usage: python scripts/init_db.py [--drop]   (--drop deletes ALL application data)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.core.database import init_db  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--drop", action="store_true")
    a = ap.parse_args()
    if a.drop and input("Type DROP to delete all application data: ") != "DROP":
        sys.exit("aborted")
    init_db(drop=a.drop)
    print("database ready")
