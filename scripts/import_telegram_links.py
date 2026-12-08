"""Admin bulk-link of Telegram chats from company_files/telegram_contacts.csv.

This is the admin's verified list of chats (simulator scenario). Run as an admin user:
    python scripts/import_telegram_links.py --admin <admin_username>
Each link is audited. Contact names go straight into the vault; nothing is printed.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from backend.core.config import get_settings  # noqa: E402
from backend.core.database import SessionLocal  # noqa: E402
from backend.core.dependencies import audit  # noqa: E402
from backend.ingestion.clean_exports import parse_simple_csv  # noqa: E402
from backend.models import User  # noqa: E402
from backend.privacy.vault import load_known_entities  # noqa: E402
from backend.services.admin_service import AdminError, link_chat  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--admin", required=True)
    a = ap.parse_args()
    load_known_entities()
    db = SessionLocal()
    admin = db.execute(select(User).where(User.username == a.admin, User.role == "admin")).scalar_one_or_none()
    if admin is None:
        sys.exit("admin user not found")
    rows = parse_simple_csv(get_settings().company_dir / "telegram_contacts.csv")
    ok = 0
    for r in rows:
        try:
            link = link_chat(db, admin, r["chat_id"], r["party_id"], r.get("contact_name"),
                             note="bulk import of verified simulator contacts")
            audit(db, admin, "telegram_link", "telegram_link", link.id, "success", {"party_id": r["party_id"]})
            ok += 1
        except AdminError as e:
            print("skipped one row:", e)
    print(f"linked {ok} chats")
    db.close()
