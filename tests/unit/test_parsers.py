"""Parsers on the real exports (skipped if the capstone data folder is absent)."""
import pytest

from backend.core.config import get_settings
from backend.ingestion import clean_exports as ce
from backend.ingestion.clean_emails import parse_eml
from backend.ingestion.file_classifier import UnsafeFile, classify_page, validate_file

E = get_settings().exports_dir
pytestmark = pytest.mark.skipif(not E.exists(), reason="capstone data not available")


def test_job_list_skips_headers_and_subtotals():
    r = ce.parse_job_list(E / "LEGACY_JOB_LIST.txt")
    assert len(r.records) == 100 and not r.warnings
    assert r.skipped["subtotal"] >= 5 and r.skipped["page_header"] >= 3


def test_charges_reconcile_with_report_totals():
    r = ce.parse_charges(E / "LEGACY_CHARGES.csv")
    assert len(r.records) == 693 and not r.warnings
    assert any(x["amount"] < 0 for x in r.records)            # trailing-minus credit notes


def test_container_list_and_se16():
    assert len(ce.parse_container_list(E / "LEGACY_CONTAINER_LIST.csv").records) == 167
    assert len(ce.parse_cusref(E / "SE16_CUSREF.txt").records) == 100
    assert len(ce.parse_prmmst(E / "SE16_PRMMST.txt").records) == 49


def test_tracker_all_sheets():
    r = ce.parse_tracker(E / "Ops_Tracker.xlsx")
    assert {x["sheet"] for x in r.records} >= {"EXPORT", "AUG 26", "NOV 26 (current)"}
    assert all(x["job_no"].isupper() for x in r.records)


def test_email_signature_removed():
    p = sorted((E / "emails").glob("*.eml"))[0]
    em = parse_eml(p)
    assert "Best regards" not in em.body


def test_page_classifier_on_noisy_titles():
    assert classify_page("DELI VERY ORDER Tanjung\nD/O NO DATE")[0] == "DO"
    assert classify_page("Customs DECLARATION PORM K2\nEXPORTER")[0] == "K2"
    assert classify_page("IDENTITY CARD (SPECIMEN - FICTIONAL)\n660823-00-9440")[0] == "ID_CARD"


def test_unsafe_files_rejected(tmp_path):
    bad = tmp_path / "x.pdf"
    bad.write_bytes(b"MZ\x90\x00 not a pdf")
    with pytest.raises(UnsafeFile):
        validate_file(bad)
    exe = tmp_path / "y.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(UnsafeFile):
        validate_file(exe)
