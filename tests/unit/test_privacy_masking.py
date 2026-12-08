"""Privacy gateway unit tests: structured fields, free text, OCR text, messages."""
import pytest

from backend.privacy.detector import TOKEN_RE, KnownEntityIndex, detect, redact_for_log
from backend.privacy.gateway import PrivacyBlocked, get_gateway
from backend.privacy.masker import mask_text


@pytest.fixture()
def known():
    k = KnownEntityIndex()
    for v, kind in [("Rajendran a/l Krishnan", "PERSON"), ("Suria Mesra Sdn Bhd", "ORG"),
                    ("Rosdi bin Kassim", "PERSON"), ("Mohd Hafiz bin Ismail", "PERSON")]:
        k.add(v, kind)
    return k


def kinds(text, known, ocr=False):
    return sorted({s.kind for s in detect(text, known, ocr=ocr)})


def test_blueprint_example(known):
    out = mask_text("Please contact Mr Example at 012-3456789 regarding the delivery.", known).text
    assert "Example" not in out and "3456789" not in out and "[PERSON_" in out and "[PHONE_" in out


def test_identity_numbers_and_ic_label(known):
    out = mask_text("Driver: Chan Ah Kow   IC: 860824-00-3833   Vehicle: VBR 1026", known).text
    for leak in ("Chan Ah Kow", "860824", "VBR 1026"):
        assert leak not in out


def test_business_identifiers_are_kept(known):
    t = "K1/26/PKL/5296466 HS 85395000 CIF 58,298.71 on 16/09/2026 KMRU1436089 PLCN26188348 IM260001"
    assert mask_text(t, known).text == t


def test_email_signature_like_block(known):
    t = "Rajendran a/l Krishnan\nPurchasing Executive\nTel: +60 3-5555 8818 | HP: +60 12-555 2977\nrajendran.krishnan@suriamesra.example"
    out = mask_text(t, known).text
    assert "Rajendran" not in out and "5555" not in out and "@" not in out


def test_ocr_garbled_ic_and_names(known):
    t = "Driver: Rosdi bin Kassim IC: 8707] 8-00-9889 Vehicle: JKA 7998"
    out = mask_text(t, known, ocr=True).text
    assert "8707" not in out and "9889" not in out and "Rosdi" not in out


def test_ocr_fuzzy_name_match(known):
    out = mask_text("Contact Rajendran a/I Krishnan +60 12-555 3750", known, ocr=True).text
    assert "Krishnan" not in out and "3750" not in out


def test_handwritten_note_ocr(known):
    out = mask_text("pls call Lee 012-555 8300", known, ocr=True).text
    assert "Lee" not in out and "8300" not in out


def test_tokens_are_stable_and_not_guessable(known):
    a = mask_text("Hi Rajendran a/l Krishnan", known).text
    b = mask_text("Dear Rajendran a/l Krishnan,", known).text
    ta, tb = TOKEN_RE.findall(a), TOKEN_RE.findall(b)
    assert ta and ta == tb and "rajendran" not in ta[0].lower()


def test_gateway_blocks_residual_pii():
    with pytest.raises(PrivacyBlocked):
        get_gateway().assert_safe_for_external({"messages": [{"content": "call me at +60 12-555 7531"}]}, "test")


def test_gateway_blocks_images():
    with pytest.raises(PrivacyBlocked):
        get_gateway().assert_safe_for_external({"image": "data:image/png;base64,AAAA"}, "test")


def test_gateway_allows_masked_payload():
    get_gateway().assert_safe_for_external({"messages": [{"content": "Hi [PERSON_1a2b3c4d], job IM260001"}]}, "test")


def test_log_redaction():
    assert "555 7531" not in redact_for_log("user phone +60 12-555 7531 logged")


def test_malay_customer_message(known):
    out = mask_text("Tolong check, saya Rajendran a/l Krishnan, hubungi 012-555 2977", known).text
    assert "Rajendran" not in out and "2977" not in out
