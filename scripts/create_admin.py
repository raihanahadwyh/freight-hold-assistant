"""Create the first admin account (interactive; no default passwords).

Usage: python scripts/create_admin.py
Further users (operations, supervisor) are created by the admin in the app.
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.core.database import SessionLocal, init_db  # noqa: E402
from backend.services.admin_service import AdminError, create_user  # noqa: E402

if __name__ == "__main__":
    init_db()
    username = input("admin username: ").strip()
    full_name = input("full name: ").strip()
    email = input("work e-mail: ").strip()
    pw = getpass.getpass("password (min 12 chars, letters+digits): ")
    if pw != getpass.getpass("repeat password: "):
        sys.exit("passwords differ")
    db = SessionLocal()
    try:
        create_user(db, username, full_name, email, "admin", pw)
        print("admin created")
    except AdminError as e:
        sys.exit(str(e))
    finally:
        db.close()
