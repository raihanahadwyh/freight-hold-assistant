from decimal import Decimal

from backend.services.mismatch_detector import compare_documents


def doc(t, did, **f):
    return (t, did, 1, {"_read_by": "text", **f})


def statuses(rows, field):
    return [r["status"] for r in rows if r["field"] == field]


def test_weight_within_one_percent_is_not_a_mismatch():
    rows = compare_documents("import", [doc("BL", "a", gross_kg=Decimal("1000.0")), doc("PL", "b", gross_kg=Decimal("1005.0"))])
    assert statuses(rows, "gross_weight") == ["match"]


def test_one_tonne_equals_1000_kg_after_normalisation():
    rows = compare_documents("import", [doc("BL", "a", gross_kg=Decimal("1000.0")), doc("PL", "b", gross_kg=Decimal("1000"))])
    assert statuses(rows, "gross_weight") == ["match"]


def test_real_weight_difference_is_confirmed():
    rows = compare_documents("import", [doc("BL", "a", gross_kg=Decimal("358.5")), doc("PL", "b", gross_kg=Decimal("313.3"))])
    assert statuses(rows, "gross_weight") == ["confirmed"]


def test_punctuation_in_company_name_is_not_a_mismatch():
    rows = compare_documents("import", [doc("BL", "a", consignee="Zenith Polymer Sdn. Bhd."),
                                        doc("INV", "b", buyer="ZENITH POLYMER SDN BHD")])
    assert statuses(rows, "consignee") == ["match"]


def test_different_company_is_confirmed_mismatch():
    rows = compare_documents("import", [doc("BL", "a", consignee="Golden Anchor Sdn Bhd"),
                                        doc("INV", "b", buyer="Lestari Electronics Sdn Bhd")])
    assert statuses(rows, "consignee") == ["confirmed"]


def test_similar_name_is_not_auto_declared_identical():
    rows = compare_documents("import", [doc("BL", "a", consignee="Zenith Polymer Sdn Bhd"),
                                        doc("INV", "b", buyer="Zenith Polymers Sdn Bhd")])
    assert statuses(rows, "consignee") == ["possible"]


def test_ocr_values_downgrade_to_possible():
    a = ("BL", "a", 1, {"_read_by": "ocr", "gross_kg": Decimal("2017.7")})
    rows = compare_documents("import", [a, doc("PL", "b", gross_kg=Decimal("1743.3"))])
    assert statuses(rows, "gross_weight") == ["possible"]


def test_quantity_invoice_vs_declaration():
    rows = compare_documents("import", [doc("INV", "a", total_qty=1350), doc("K1", "b", quantity=1855)])
    assert statuses(rows, "quantity") == ["confirmed"]
