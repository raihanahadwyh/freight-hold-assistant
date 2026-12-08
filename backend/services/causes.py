"""Cause taxonomy: one place that ties a cause to its direction, responsible party (per
POL-01 v2 "Who pays"), customer-facing wording and the current procedure that covers it.

These mappings come from the company files (POL-01 v2, SOP-IMP-01..09 v3, SOP-EXP-01..03 v3)
and are documented as assumptions in docs/workflow.md.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Cause:
    code: str
    label: str
    direction: str           # import / export / both
    party: str               # who caused it / pays per POL-01
    payer_note: str
    sop: str | None
    customer_text: str       # safe, factual phrasing for drafts
    creates_dd: bool = True


CAUSES: dict[str, Cause] = {c.code: c for c in [
    Cause("customs_hs_query", "Customs query on HS classification", "import", "consignee",
          "Consignee (classification)", "SOP-IMP-01",
          "Customs has queried the tariff (HS) classification of the goods and is holding the container until it is accepted."),
    Cause("customs_valuation_query", "Customs query on declared value", "import", "consignee",
          "Consignee (valuation)", "SOP-IMP-02",
          "Customs has queried the declared value and asked for proof of payment before approving the declaration."),
    Cause("customs_examination", "Customs physical examination", "import", "consignee",
          "Consignee; waiver may be requested", "SOP-IMP-03",
          "The container was selected by Customs for physical examination."),
    Cause("permit_pending", "Import permit / agency approval pending", "import", "consignee",
          "Consignee (permit)", "SOP-IMP-04",
          "The import permit / agency approval required for these goods has not been approved yet, so Customs cannot release the container."),
    Cause("duty_unpaid", "Duty and tax payment pending", "import", "consignee",
          "Consignee (duty)", "SOP-IMP-05",
          "Import duty and tax have been assessed and release is only possible after payment is credited."),
    Cause("do_not_released", "Delivery order not released (freight unpaid / B/L not surrendered)", "import",
          "shipper", "Billed to consignee; recoverable from shipper", "SOP-IMP-06",
          "The shipping line has not released the delivery order because freight or the original B/L is outstanding at origin."),
    Cause("document_mismatch", "Document mismatch / amendment", "both", "shipper",
          "Billed to consignee; recoverable from shipper (document error)", "SOP-IMP-07",
          "The shipping documents do not agree with each other and a corrected document has been requested."),
    Cause("vessel_delay", "Vessel delay", "both", "carrier", "No D&D (free time starts at discharge)",
          "SOP-IMP-08", "The vessel arrived later than planned according to the carrier's notice.", creates_dd=False),
    Cause("port_congestion", "Port / terminal congestion", "import", "terminal",
          "Claim from carrier or terminal", "SOP-IMP-08",
          "The terminal reported congestion and gate slots were not available."),
    Cause("consignee_not_ready", "Consignee not ready to receive", "import", "consignee",
          "Consignee", "SOP-IMP-09", "Delivery was held at the consignee's request because the warehouse could not receive the container."),
    Cause("haulier_shortage", "Haulier / trailer shortage", "import", "haulier",
          "Company, with supervisor approval (company-booked haulier)", "SOP-IMP-09",
          "No trailer was available for collection after release."),
    Cause("missed_cutoff", "Missed vessel cut-off (late documents)", "export", "shipper",
          "Exporter", "SOP-EXP-01",
          "The shipping documents were received after the vessel cut-off, so the cargo moves to the next vessel."),
    Cause("vgm_missing", "VGM not filed before cut-off", "export", "shipper", "Exporter", "SOP-EXP-01",
          "The verified gross mass (VGM) was not filed before the cut-off, so the terminal could not accept the container."),
    Cause("k2_query", "K2 export declaration query", "export", "shipper", "Exporter", "SOP-EXP-02",
          "Customs has queried the K2 export declaration and the container cannot be gated in until it is approved."),
    Cause("export_permit_pending", "Export permit / certificate pending", "export", "shipper", "Exporter",
          "SOP-EXP-02", "The export licence / certificate required for these goods is still pending approval."),
    Cause("rolled_cargo", "Cargo rolled by carrier", "export", "carrier", "Claim from carrier", "SOP-EXP-03",
          "The carrier rolled the cargo to a later sailing because of space constraints."),
    Cause("empty_shortage", "Empty container shortage", "export", "carrier", "Claim from carrier", "SOP-EXP-03",
          "The depot had no empty container of the required size available for release."),
]}

UNKNOWN = "unknown"

PARTY_LABELS = {
    "consignee": "Consignee (customer)", "shipper": "Shipper / exporter", "carrier": "Shipping line",
    "terminal": "Terminal", "haulier": "Haulier", "customs_process": "Customs process", "unknown": "Not established",
}


def past_text(c: Cause) -> str:
    return f"The delay was caused by: {c.label[0].lower() + c.label[1:]} (now resolved)."


def past_text_ms(c: Cause) -> str:
    return f"Kelewatan disebabkan oleh: {c.label} (telah selesai)."


def cause(code: str | None) -> Cause | None:
    return CAUSES.get(code or "")
