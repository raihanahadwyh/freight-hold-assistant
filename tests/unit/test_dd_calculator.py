from datetime import date
from decimal import Decimal

from backend.ingestion.clean_exports import TariffBand
from backend.services import dd_calculator as ddc

BANDS = [TariffBand("PLCN", "Pelican Shipping", 5, 4, 5, Decimal(90), Decimal(160), date(2026, 1, 1)),
         TariffBand("PLCN", "Pelican Shipping", 5, 4, None, Decimal(150), Decimal(260), date(2026, 1, 1)),
         TariffBand("MRDN", "Meridian Line", 7, 5, 7, Decimal(85), Decimal(150), date(2026, 1, 1)),
         TariffBand("MRDN", "Meridian Line", 7, 5, None, Decimal(135), Decimal(240), date(2026, 1, 1))]
STORAGE = {"storage_free_days": 4, "storage_rate_20": Decimal(30), "storage_rate_40": Decimal(60)}


def run(direction, carrier, items, today=date(2026, 11, 20)):
    return ddc.calculate(ddc.DDInputs(direction, carrier, items, today), BANDS, STORAGE)


def test_import_matches_carrier_invoice_IM260001():
    # carrier e-mail: discharge 17/06, empty return 28/06, free 5, 6 chargeable days, RM 1,060.00 (40ft)
    r = run("import", "PLCN", [ddc.ContainerInput("KMRU1436089", "40", date(2026, 6, 17), date(2026, 6, 28))])
    c = r["containers"][0]
    assert (c["elapsed_days"], c["chargeable_days"], c["amount"]) == (11, 6, "1060.00")
    assert c["tier_breakdown"][0]["days"] == 5 and c["tier_breakdown"][1]["days"] == 1


def test_tiers_per_container_two_boxes_IM260002():
    items = [ddc.ContainerInput(n, "40", date(2026, 6, 16), date(2026, 7, 2)) for n in ("A", "B")]
    r = run("import", "MRDN", items)
    assert r["total_amount"] == "3060.00"          # 2 x (7*150 + 2*240)


def test_no_charge_within_free_time():
    r = run("import", "PLCN", [ddc.ContainerInput("X", "20", date(2026, 6, 1), date(2026, 6, 6))])
    assert r["containers"][0]["chargeable_days"] == 0 and r["total_amount"] == "0.00"


def test_missing_end_date_accrues_as_estimate():
    r = run("import", "PLCN", [ddc.ContainerInput("X", "20", date(2026, 11, 10), None)])
    c = r["containers"][0]
    assert c["end_is_estimate"] and c["status"] == "estimate" and c["chargeable_days"] == 5


def test_missing_start_date_is_not_calculated():
    r = run("import", "PLCN", [ddc.ContainerInput("X", "20", None, None)])
    assert r["containers"][0]["status"] == "missing_dates" and r["validation_problems"]


def test_export_detention_and_storage_EX260009_like():
    r = run("export", "PLCN", [ddc.ContainerInput("X", "20", date(2026, 6, 21), date(2026, 6, 29),
                                                  storage_start=date(2026, 6, 29), storage_end=date(2026, 7, 4))])
    det, sto = r["containers"]
    assert det["chargeable_days"] == 4 and sto["chargeable_days"] == 1 and sto["amount"] == "30.00"


def test_money_is_decimal_not_float():
    r = run("import", "PLCN", [ddc.ContainerInput("X", "20", date(2026, 6, 1), date(2026, 6, 13))])
    assert isinstance(r["total_amount"], str) and "." in r["total_amount"]


def test_attribution_pol01_min_of_hold_and_chargeable():
    r = run("import", "PLCN", [ddc.ContainerInput("X", "40", date(2026, 6, 17), date(2026, 6, 28))])
    holds = [ddc.Hold("customs_hs_query", "consignee", date(2026, 6, 18), date(2026, 6, 22), ["EV-1"])]
    a = ddc.allocate_delay_causes(r, holds)
    parts = a["per_container"][0]["allocation"]
    assert parts[0]["days_caused"] == 4 and parts[0]["cause"] == "customs_hs_query"
    assert parts[1]["cause"] == "unattributed" and parts[1]["days_caused"] == 2
    assert sum(Decimal(p["amount"]) for p in parts) == Decimal("1060.00")


def test_no_day_assigned_without_evidence():
    r = run("import", "PLCN", [ddc.ContainerInput("X", "40", date(2026, 6, 17), date(2026, 6, 28))])
    a = ddc.allocate_delay_causes(r, [])
    assert a["by_cause"][0]["cause"] == "unattributed" and a["by_cause"][0]["days"] == 6
