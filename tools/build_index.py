"""Build the procedures + closed-cases RAG index (masked before embedding).

Usage: python -m tools.build_index
"""
import json

from backend.core.database import init_db
from backend.privacy.vault import load_known_entities
from backend.rag.indexer import build_index

if __name__ == "__main__":
    init_db()
    n = load_known_entities()
    stats = build_index()
    print(json.dumps({"known_entities_loaded": n, **stats}, indent=2))
