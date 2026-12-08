from datetime import date
from decimal import Decimal

from backend.ingestion.normalizer import (find_containers, iso6346_check_digit, normalize_company,
                                          normalize_container, parse_date, parse_legacy_amount, weight_to_kg)


def test_container_formats_normalise_to_same_id():
    for raw in ["FQVU 522259-5", "fqvu5222595", "FQVU-5222595", "FQVU 522259 5"]:
        c = normalize_container(raw)
        assert c.normalized == "FQVU5222595" and c.check_digit_ok


def test_container_check_digit_detects_typo():
    c = normalize_container("FQVU5222596")
    assert c.valid_format and not c.check_digit_ok and c.warning


def test_invalid_container_is_flagged_not_dropped():
    c = normalize_container("ABC123")
    assert c.normalized is None and c.warning


def test_iso6346_known_value():
    assert iso6346_check_digit("CSQU305438") == 3


def test_legacy_amounts_comma_decimal_and_trailing_minus():
    assert parse_legacy_amount("1.320,00") == Decimal("1320.00")
    assert parse_legacy_amount("830,00-") == Decimal("-830.00")
    assert parse_legacy_amount("") is None


def test_dates_day_first_and_variants():
    assert parse_date("15.06.26") == date(2026, 6, 15)
    assert parse_date("20.11.2026") == date(2026, 11, 20)
    assert parse_date("03-Jul") == date(2026, 7, 3)
    assert parse_date("2026-06-14") == date(2026, 6, 14)
    assert parse_date("31/02/2026") is None


def test_weight_units():
    assert weight_to_kg("1", "t") == Decimal("1000.0")
    assert weight_to_kg("1,000", "KGS") == Decimal("1000.0")


def test_company_normalisation_ignores_punctuation_and_legal_form():
    assert normalize_company("Zenith Polymer Sdn. Bhd.") == normalize_company("ZENITH POLYMER SDN BHD")
    assert normalize_company("Brandt Maschinenteile GmbH") == "brandt maschinenteile"


def test_find_containers_in_free_text():
    assert find_containers("Boleh update status kontena XQZU 720298 6? and TZWU-8653950") == \
        ["XQZU7202986", "TZWU8653950"]
