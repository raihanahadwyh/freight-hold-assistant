"""Capture screenshots of the Streamlit app for the README (masked data only).

Usage: python -m tools.screenshots --user ops1 --password ... [--out docs/screenshots]
Requires the API and Streamlit to be running and `pip install playwright`.
"""
import argparse
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

PAGES = [("dashboard", None), ("investigation", "IM260097"), ("approval", None), ("chatbot", None)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--base", default="http://127.0.0.1:8501")
    ap.add_argument("--out", default="docs/screenshots")
    ap.add_argument("--chrome", default=None)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=a.chrome) if a.chrome else p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000})
        pg.goto(a.base)
        pg.get_by_label("Username").fill(a.user)
        pg.get_by_label("Password", exact=True).fill(a.password)
        pg.get_by_role("button", name="Sign in").click()
        time.sleep(4)
        pg.screenshot(path=str(out / "01_dashboard.png"), full_page=True)
        pg.get_by_role("link", name="Shipment Investigation").click()
        time.sleep(2)
        pg.get_by_label("Job / container / B/L number").fill("TZWU 154977 5")
        pg.get_by_role("button", name="Investigate").click()
        time.sleep(4)
        pg.screenshot(path=str(out / "02_investigation.png"), full_page=True)
        pg.get_by_role("tab", name="D&D").click()
        time.sleep(1)
        pg.screenshot(path=str(out / "03_dd.png"), full_page=True)
        pg.get_by_role("tab", name="Documents & mismatches").click()
        time.sleep(1)
        pg.screenshot(path=str(out / "04_mismatches.png"), full_page=True)
        pg.get_by_role("link", name="Reply Approval").click()
        time.sleep(4)
        pg.screenshot(path=str(out / "05_approval.png"), full_page=True)
        pg.get_by_role("link", name="Staff Chatbot").click()
        time.sleep(2)
        box = pg.get_by_placeholder("e.g. What do we do when a permit is pending?  /  Which tickets are overdue?")
        box.fill("What do we do when an import permit is pending?")
        box.press("Enter")
        time.sleep(4)
        box.fill("Which tickets are pending review?")
        box.press("Enter")
        time.sleep(4)
        pg.screenshot(path=str(out / "06_chatbot.png"), full_page=True)
        b.close()
    print("screenshots written to", out)


if __name__ == "__main__":
    main()
