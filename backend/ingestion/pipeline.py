"""End-to-end ingestion of the capstone exports into the protected application store.

Order matters for privacy: the known-entity dictionary is built from every protected
source FIRST, so that free text from any later source is masked with complete knowledge.
Nothing unmasked is written to the application tables; originals stay in the source
folder (read-only) and are referenced by hash.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, text

from backend.core.config import get_settings
from backend.core.database import SessionLocal
from backend.core.logging import get_logger
from backend.ingestion import clean_emails, clean_exports
from backend.ingestion.extract_pdf import extract_documents
from backend.ingestion.file_classifier import UnsafeFile, validate_file
from backend.ingestion.normalizer import find_containers, normalize_company
from backend.ingestion.ocr import LOW_CONFIDENCE
from backend.ingestion.record_linker import (LinkIndex, jobs_in_terminal_window, link_by_profile, link_text,
                                             recover_ids)
from backend.models import (Charge, Container, Customer, CustomsDeclaration, Document, DocumentMismatch,
                            DocumentPage, EmailRecord, Evidence, Permit, Shipment, TrackerRemark)
from backend.privacy.detector import KNOWN
from backend.privacy.masker import mask_text
from backend.privacy.vault import get_vault
from backend.services import evidence_rules as er
from backend.services.causes import cause as get_cause

log = get_logger("ingest")

CARRIERS = {"MRDN": "Meridian Line", "ORCH": "Orchid Container Line", "PLCN": "Pelican Shipping",
            "TJMR": "Tanjung Marine"}
NOT_PERSONAL_ORGS = {"Selat Bestari Logistics Sdn Bhd", "Sri Rakyat Transport", *CARRIERS.values()}


@dataclass
class IngestReport:
    counts: Counter = field(default_factory=Counter)
    warnings: list = field(default_factory=list)
    mask_counts: Counter = field(default_factory=Counter)

    def warn(self, w: str):
        self.warnings.append(w)


def _sha(s: str | bytes) -> str:
    return hashlib.sha256(s.encode() if isinstance(s, str) else s).hexdigest()


class Ingestor:
    def __init__(self, exports: Path | None = None, company: Path | None = None):
        s = get_settings()
        self.exports = Path(exports or s.exports_dir)
        self.company = Path(company or s.company_dir)
        self.report = IngestReport()
        self.vault = get_vault()
        self.idx = LinkIndex()
        self.ev_seq: Counter = Counter()

    # ------------------------------------------------------------------ helpers
    def mask(self, t: str | None, ocr: bool = False) -> str:
        if not t:
            return t or ""
        r = mask_text(t, vault=self.vault, ocr=ocr)
        self.report.mask_counts.update(r.counts)
        return r.text

    def add_known(self, value, kind):
        if value and str(value).strip() and str(value).strip() not in NOT_PERSONAL_ORGS:
            KNOWN.add(str(value).strip(), kind)
            self.vault.token_for(kind, str(value).strip())

    def new_ev_id(self, job: str) -> str:
        self.ev_seq[job] += 1
        return f"EV-{job}-{self.ev_seq[job]:03d}"

    # ------------------------------------------------------------------ main
    def run(self) -> IngestReport:
        db = SessionLocal()
        try:
            self._reset(db)
            self._load_raw()
            self._build_dictionary()
            self._load_master(db)
            self._load_tracker(db)
            self._load_emails(db)
            self._load_documents(db)
            self._table_events(db)
            db.commit()
            self.vault.flush()
            self.report.counts["vault_tokens"] = db.execute(text("select count(*) from vault.entries")).scalar()
        finally:
            db.close()
        log.info(f"ingestion finished: {dict(self.report.counts)}")
        return self.report

    def _reset(self, db):
        for m in (Evidence, DocumentMismatch, DocumentPage, Document, EmailRecord, TrackerRemark, Charge,
                  CustomsDeclaration, Permit, Container):
            db.execute(delete(m))
        db.execute(text("UPDATE tickets SET shipment_id = NULL"))
        db.execute(delete(Shipment))
        db.commit()

    # ------------------------------------------------------------------ 1. raw parse
    def _load_raw(self):
        e = self.exports
        for f in ["LEGACY_JOB_LIST.txt", "LEGACY_CONTAINER_LIST.csv", "LEGACY_CHARGES.csv", "SE16_CUSREF.txt",
                  "SE16_PRMMST.txt", "SE16_PTYMST.txt", "Ops_Tracker.xlsx"]:
            validate_file(e / f, e)
        self.jobs = clean_exports.parse_job_list(e / "LEGACY_JOB_LIST.txt")
        self.containers = clean_exports.parse_container_list(e / "LEGACY_CONTAINER_LIST.csv")
        self.charges = clean_exports.parse_charges(e / "LEGACY_CHARGES.csv")
        self.cusref = clean_exports.parse_cusref(e / "SE16_CUSREF.txt")
        self.prmmst = clean_exports.parse_prmmst(e / "SE16_PRMMST.txt")
        self.parties = clean_exports.parse_ptymst(e / "SE16_PTYMST.txt")
        self.tracker = clean_exports.parse_tracker(e / "Ops_Tracker.xlsx")
        for pr in (self.jobs, self.containers, self.charges, self.cusref, self.prmmst, self.parties, self.tracker):
            self.report.warnings += pr.warnings
        self.emails = []
        for p in sorted((e / "emails").glob("*.eml")):
            try:
                validate_file(p, e)
                self.emails.append(clean_emails.parse_eml(p))
            except UnsafeFile as ex:
                self.report.warn(f"skipped unsafe file: {ex}")
        self.telegram_contacts = clean_exports.parse_simple_csv(self.company / "telegram_contacts.csv")
        self.report.counts.update(jobs=len(self.jobs.records), containers=len(self.containers.records),
                                  charges=len(self.charges.records), emails=len(self.emails))

    # ------------------------------------------------------------------ 2. dictionary
    def _build_dictionary(self):
        for p in self.parties.records:
            self.add_known(p.get("NAME"), "ORG")
            self.add_known(p.get("CONTACT"), "PERSON")
            self.add_known(p.get("PHONE"), "PHONE")
            self.add_known(p.get("EMAIL"), "EMAIL")
            self.add_known(p.get("ADDR"), "ADDRESS")
            self.add_known(p.get("NRIC"), "NRIC")
        for j in self.jobs.records:
            self.add_known(j["customer_name_truncated"], "ORG")
        for c in self.telegram_contacts:
            self.add_known(c.get("company"), "ORG")
            self.add_known(c.get("contact_name"), "PERSON")
            self.add_known(c.get("phone"), "PHONE")
            self.add_known(c.get("chat_id"), "CHATID")
        for t in self.tracker.records:
            self.add_known(t.get("customer"), "ORG")
            self.add_known(t.get("pic"), "PERSON")
            if t.get("contact"):
                m = re.match(r"(.+?)\s+(\+?\d[\d\s\-]+)$", str(t["contact"]))
                if m:
                    self.add_known(m.group(1), "PERSON")
                    self.add_known(m.group(2), "PHONE")
        for em in self.emails:
            for name, addr in ((em.from_name, em.from_addr), (em.to_name, em.to_addr)):
                if name and name not in ("SMK Notification",):
                    self.add_known(name, "PERSON")
                self.add_known(addr, "EMAIL")
            for v, k in clean_emails.signature_entities(em.signature):
                if k == "PERSON" and len(v.split()) >= 2:
                    self.add_known(v, k)
                elif k != "PERSON":
                    self.add_known(v, k)
            for m in re.finditer(r"(?:Shipper|Buyer):\s*([^.\n]+?(?:Ltd|GmbH|PT|AB|Inc|Sdn Bhd))", em.body):
                self.add_known(m.group(1), "ORG")
        self.report.counts["dictionary_entries"] = len(KNOWN)

    # ------------------------------------------------------------------ 3. master data
    def _load_master(self, db):
        # customers (local parties); job list names are truncated to 23 chars -> prefix match
        local = [p for p in self.parties.records if p.get("PTYPE") == "LOCAL"]
        name_to_party = {}
        for p in local:
            name_to_party.setdefault(normalize_company(p["NAME"]), []).append(p)
        self.customers = {}
        existing = {c.party_id: c for c in db.query(Customer).all()}
        for p in self.parties.records:
            sole = bool(p.get("NRIC")) or "enterprise" in (p.get("NAME") or "").lower()
            c = existing.get(p["PARTYID"])
            if c is None:
                c = Customer(party_id=p["PARTYID"])
                db.add(c)
            # party-scoped pseudonym (two party ids can share a company name)
            c.customer_token = f"[CUSTOMER_{self.vault.keyed_hash('party|' + p['PARTYID'])[:8]}]"
            c.party_type = p.get("PTYPE") or ""
            c.country = p.get("COUNTRY") or ""
            c.is_sole_proprietor = sole
            self.customers[p["PARTYID"]] = c
        db.flush()

        def find_party(trunc: str):
            key = normalize_company(trunc)
            hits = [p for p in local if normalize_company(p["NAME"]).startswith(key) or
                    p["NAME"].lower().startswith(trunc.lower())]
            names = {h["NAME"] for h in hits}
            if len(names) == 1:
                # several party ids can share a company name (duplicates in the master)
                return hits[0], (len(hits) > 1)
            return None, False

        cont_by_job = defaultdict(list)
        for c in self.containers.records:
            cont_by_job[c["job_no"]].append(c)
        self.ship = {}
        for j in self.jobs.records:
            party, dup = find_party(j["customer_name_truncated"])
            warns = []
            if party is None:
                warns.append("customer could not be matched uniquely to the party master")
            elif dup:
                warns.append("customer name appears under several party ids; first id used")
            carrier = (j["bl_no"] or "")[:4] or None
            s = Shipment(job_no=j["job_no"], direction=j["direction"], bl_no=j["bl_no"], vessel=j["vessel"],
                         eta_etd=j["eta_etd"], legacy_status=j["status"],
                         customer_id=self.customers[party["PARTYID"]].id if party else None,
                         carrier_code=carrier if carrier in CARRIERS else None, link_warnings=warns)
            db.add(s)
            self.ship[j["job_no"]] = s
            self.idx.jobs[j["job_no"]] = j
            if j["bl_no"]:
                self.idx.bl_to_job[j["bl_no"]] = j["job_no"]
            self.idx.job_customer_key[j["job_no"]] = normalize_company(party["NAME"]) if party else None
        db.flush()
        for c in self.containers.records:
            s = self.ship.get(c["job_no"])
            if not s:
                self.report.warn(f"container {c['container_no']} for unknown job {c['job_no']}")
                continue
            db.add(Container(shipment_id=s.id, container_no=c["container_no"], raw_container_no=c["container_raw"],
                             check_digit_valid=c["check_digit_ok"], size=c["size"], ctype=c["ctype"], seal=c["seal"],
                             discharge_date=c["discharge"], gate_out=c["gate_out"], gate_in=c["gate_in"],
                             empty_return=c["empty_return"]))
            self.idx.container_to_jobs.setdefault(c["container_no"], []).append(c["job_no"])
        for job, cs in cont_by_job.items():
            starts = [x["discharge"] or x["gate_out"] for x in cs if (x["discharge"] or x["gate_out"])]
            ends = [x["empty_return"] or x["gate_in"] or x["gate_out"] for x in cs
                    if (x["empty_return"] or x["gate_in"] or x["gate_out"])]
            eta = self.idx.jobs.get(job, {}).get("eta_etd")
            self.idx.job_window[job] = (min(starts) if starts else eta, max(ends) if ends else None)
        for job in self.idx.jobs:
            self.idx.job_window.setdefault(job, (self.idx.jobs[job]["eta_etd"], None))
        for r in self.charges.records:
            s = self.ship.get(r["job_no"])
            if s:
                db.add(Charge(shipment_id=s.id, line_no=r["line_no"], code=r["code"], description=r["description"],
                              currency="MYR" if r["currency"] == "MYR" else r["currency"],
                              amount=r["amount_myr"], invoice_no=r["invoice_no"], posted=r["posted"]))
        for r in self.cusref.records:
            s = self.ship.get(r["JOBNO"])
            if s:
                db.add(CustomsDeclaration(shipment_id=s.id, form_type=r["FORMTYPE"], form_no=r["FORMNO"],
                                          submitted=r["SUBMITDT"], status=r["CUSSTATUS"], approved=r["APPRDT"],
                                          hs_code=r["HSCODE"], cif_myr=r["CIFMYR"], duty_myr=r["DUTYMYR"]))
                s.hs_code = r["HSCODE"]
        for r in self.prmmst.records:
            s = self.ship.get(r["JOBNO"])
            if s:
                db.add(Permit(shipment_id=s.id, permit_type=r["PRMTYPE"], permit_no=r["PRMNO"], applied=r["APPLDT"],
                              approved=r["APPRDT"], status=r["STATUS"]))
                self.idx.permit_to_job[r["PRMNO"]] = r["JOBNO"]
        db.flush()
        self.report.counts["shipments"] = len(self.ship)

    # ------------------------------------------------------------------ evidence helper
    def add_ev(self, db, job, *, source_type, source_ref, event_type, excerpt, event_date=None, cause=None,
               signal="info", document_id=None, page=None, field_=None, verification="verified",
               link_method="job_no", details=None, source_hash=""):
        s = self.ship.get(job)
        if s is None:
            return None
        c = get_cause(cause)
        if c and c.direction not in ("both", s.direction):
            cause, signal = None, "info"
        ev = Evidence(evidence_id=self.new_ev_id(job), shipment_id=s.id, source_type=source_type,
                      source_ref=source_ref, document_id=document_id, page_number=page, field=field_,
                      event_date=event_date, event_type=event_type, cause_code=cause, signal=signal,
                      party=c.party if c else None, masked_excerpt=excerpt[:600],
                      verification_status=verification, link_method=link_method, details=details or {},
                      source_hash=source_hash)
        db.add(ev)
        self.report.counts["evidence"] += 1
        return ev

    # ------------------------------------------------------------------ 4. tracker
    def _load_tracker(self, db):
        for t in self.tracker.records:
            job = t["job_no"]
            s = self.ship.get(job)
            remark = (str(t.get("remarks")).strip() if t.get("remarks") not in (None, "") else None)
            masked = self.mask(remark) if remark else None
            db.add(TrackerRemark(shipment_id=s.id if s else None, job_no_raw=t["job_raw"], sheet=t["sheet"],
                                 row_no=t["row"], status_raw=str(t.get("status") or "") or None,
                                 remark_masked=masked, containers_raw=str(t.get("container") or "")[:250],
                                 pic_token=self.vault.token_for("PERSON", t["pic"]) if t.get("pic") else None))
            if not s:
                self.report.warn(f"tracker row {t['sheet']}!{t['row']} job {job} not in job list")
                continue
            # cross-check containers listed in the tracker against the legacy list
            for cn in t["containers"]:
                if cn and job not in self.idx.container_to_jobs.get(cn, []):
                    s.link_warnings = (s.link_warnings or []) + [f"tracker lists container {cn} not in container list"]
            if not remark:
                continue
            rule = er.match_rule(remark, er.TRACKER_RULES, s.direction)
            self.add_ev(db, job, source_type="tracker", source_ref=f"Ops_Tracker.xlsx!{t['sheet']}!row{t['row']}",
                        event_type=rule.event_type, excerpt=f"Tracker remark: {masked}", cause=rule.cause,
                        signal=rule.signal, field_="Remarks", verification="uncertain" if rule.cause else "verified",
                        details={"sheet": t["sheet"], "status": t.get("status")})
        self.report.counts["tracker_rows"] = len(self.tracker.records)

    # ------------------------------------------------------------------ 5. e-mails
    def _load_emails(self, db):
        # first pass: learn job -> voyage and job -> terminal from messages that cite both
        for em in self.emails:
            link = link_text(self.idx, em.jobs, em.bls, em.containers)
            text_ = em.subject + "\n" + em.body
            for j in link.jobs:
                for v in em.vessel_voyages:
                    self.idx.add_voyage(v, j)
                m = re.search(r"(Northport|Westports)", text_)
                if m and j not in self.idx.job_terminal:
                    self.idx.job_terminal[j] = m.group(1)
            if link.jobs:
                m = re.search(r"Vessel ([A-Z]+ [A-Z]+) V\.(\d{2}[NSEW])", text_)
                if m:
                    for j in link.jobs:
                        self.idx.add_voyage(f"{m.group(1)} {m.group(2)}", j)
        # job profiles from shipment-advice e-mails (goods, units, counterpart) for level-4 linking
        self.profiles = {}
        adv = re.compile(r"opened the job for your (import|export) shipment: (.+?), ([\d,]+) units, (\d+) "
                         r"container\(s\).*?(?:Shipper|Buyer): (.+?)\. Vessel")
        for em in self.emails:
            m = adv.search(em.body.replace("\n", " "))
            if not m:
                continue
            link = link_text(self.idx, em.jobs, em.bls, em.containers)
            if len(link.jobs) == 1:
                self.profiles[link.jobs[0]] = {"goods": m.group(2), "units": int(m.group(3).replace(",", "")),
                                               "n_containers": int(m.group(4)), "counterpart": m.group(5),
                                               "party_key": self.idx.job_customer_key.get(link.jobs[0])}
        for job, rec in self.idx.jobs.items():
            if self.idx.job_terminal.get(job) and self.ship.get(job):
                self.ship[job].terminal = self.idx.job_terminal[job]

        for em in self.emails:
            text_ = em.subject + "\n" + em.body
            sent = em.sent_at.date() if em.sent_at else None
            link = link_text(self.idx, em.jobs, em.bls, em.containers, em.vessel_voyages, em.subject, sent)
            rule = None
            m_subj = self.mask(em.subject)
            m_body = self.mask(em.body)
            if link.method == "none":
                rule = er.match_rule(text_, er.EMAIL_RULES, "import")
                if rule and rule.event_type == "port_congestion" and sent:
                    term = re.search(r"(Northport|Westport)", text_)
                    dd = er.extract_dates(text_, sent).get("delay_days", 0)
                    if term:
                        jobs = jobs_in_terminal_window(self.idx, term.group(1), sent, dd)
                        if jobs:
                            link.jobs, link.method, link.confidence = jobs, "terminal_window", "low"
            related = bool(link.jobs)
            db.add(EmailRecord(file_name=em.file_name, sent_at=em.sent_at, sender_org=em.sender_org,
                               from_token=self.vault.token_for("EMAIL", em.from_addr or "unknown"),
                               to_token=self.vault.token_for("EMAIL", em.to_addr or "unknown"),
                               subject_masked=m_subj, body_masked=m_body, linked_jobs=link.jobs,
                               link_method=link.method, sha256=em.sha256, is_shipment_related=related))
            if not related:
                self.report.counts["emails_unlinked"] += 1
                continue
            self.report.counts["emails_linked"] += 1
            for j in link.jobs:
                s = self.ship[j]
                # A message that cites this job but names a different vessel is probably mislabelled
                if link.method == "job_no" and em.vessel_voyages and s.vessel and not any(
                        v.startswith(s.vessel.upper()) for v in em.vessel_voyages):
                    link.warnings = link.warnings + [f"message names vessel {em.vessel_voyages[0]} but {j} is on {s.vessel}"]
                    link.confidence = "medium"
                r = er.match_rule(text_, er.EMAIL_RULES, s.direction)
                if r is None:
                    continue
                dates = er.extract_dates(text_, sent)
                verification = {"high": "verified", "medium": "verified", "low": "uncertain"}[link.confidence]
                if link.warnings:
                    verification = "uncertain"
                    s.link_warnings = (s.link_warnings or []) + [f"{em.file_name}: {w}" for w in link.warnings]
                self.add_ev(db, j, source_type="email", source_ref=em.file_name, event_type=r.event_type,
                            excerpt=f"[{em.sender_org}] {m_subj} :: {m_body[:400]}", event_date=sent, cause=r.cause,
                            signal=r.signal, verification=verification, link_method=link.method,
                            details={k: (v.isoformat() if isinstance(v, date) else v) for k, v in dates.items()}
                            | {"sender_org": em.sender_org}, source_hash=em.sha256)

    # ------------------------------------------------------------------ 6. documents
    def _load_documents(self, db):
        ddir = self.exports / "documents"
        per_job_docs = defaultdict(list)
        n = 0
        extracted_all = []
        for p in sorted(ddir.glob("*.pdf")):
            try:
                validate_file(p, self.exports)
            except UnsafeFile as ex:
                self.report.warn(f"skipped unsafe file: {ex}")
                continue
            for x in extract_documents(p):
                extracted_all.append(x)
                # harvest names printed on documents into the dictionary before masking
                f = x.fields
                for k in ("shipper", "consignee", "seller", "buyer", "party", "applicant", "deliver_to"):
                    if f.get(k):
                        self.add_known(f[k], "ORG")
                for m in re.finditer(r"(?:Attn:|Contact|Signed:|Driver:|Signed for the Carrier \([^)]*\):)\s*"
                                     r"([A-Z][a-z]+(?: (?:bin|binti|a/l|a/p|[A-Z][a-z]+))+)", x.text):
                    self.add_known(m.group(1), "PERSON")
        # PL invoice ref -> B/L (to link invoices that carry no B/L)
        for x in extracted_all:
            if x.doc_type == "PL" and x.fields.get("invoice_ref") and x.fields.get("bl_no"):
                self.idx.invoice_to_bl[x.fields["invoice_ref"]] = x.fields["bl_no"]
        for x in extracted_all:
            n += 1
            f = x.fields
            doc_id = f"DOC-{x.sha256[:8]}-{x.pages[0]}"
            bls = [f["bl_no"]] if f.get("bl_no") else []
            if x.doc_type == "INV" and not bls and f.get("invoice_no") in self.idx.invoice_to_bl:
                bls = [self.idx.invoice_to_bl[f["invoice_no"]]]
            jobs = list(f.get("job_refs") or [])
            if x.doc_type == "PERMIT" and f.get("permit_no") in self.idx.permit_to_job:
                jobs.append(self.idx.permit_to_job[f["permit_no"]])
            cns = list(f.get("containers") or [])
            if x.is_scanned:
                rb, rc = recover_ids(x.text, set(self.idx.bl_to_job), set(self.idx.container_to_jobs))
                if rb and not bls:
                    bls = rb
                cns = sorted(set(cns) | set(rc))
            link = link_text(self.idx, jobs, bls, cns)
            method = link.method
            if not link.jobs and x.doc_type in ("INV", "PL", "PERMIT", "BL", "K1", "K2"):
                pk = self._party_key(f, x.doc_type, x.text)
                qty = f.get("total_qty") if x.doc_type == "INV" else f.get("quantity")
                prof = link_by_profile(self.profiles, pk, f.get("description") or f.get("permit_type"), qty)
                if prof:
                    link.jobs, link.method, link.confidence = prof, "customer_goods_qty", "medium"
                    method = link.method
            if not link.jobs:
                # last resort: the file-name convention (K1_<job>, PERMIT_<job>, BL_<bl>, DO_<bl>)
                hint = re.search(r"_((?:IM|EX)26\d{4}|[A-Z]{4}26\d{6})\.pdf$", x.source_file)
                if hint:
                    link = link_text(self.idx, [hint.group(1)], [hint.group(1)], [])
                    method = "filename_hint" if link.jobs else "none"
            is_id = x.doc_type == "ID_CARD"
            masked_pages = []
            for pt in x.page_texts:
                if is_id:
                    mt = "[ID_DOCUMENT_REDACTED: identity document text withheld]"
                elif pt.ocr_used and (pt.confidence or 0) < LOW_CONFIDENCE:
                    # Unreadable scan: the text cannot be masked reliably and has no evidential value.
                    mt = ("[LOW_CONFIDENCE_OCR_TEXT_WITHHELD: page unreadable by OCR; open the original "
                          "(authorised staff) for manual review]")
                    self.report.counts["pages_withheld_low_ocr"] += 1
                else:
                    mt = self.mask(pt.text, ocr=pt.ocr_used)
                masked_pages.append(mt)
                db.add(DocumentPage(source_file=x.source_file, page_no=pt.page_no, doc_id=doc_id, ocr_used=pt.ocr_used,
                                    rotation_applied=pt.rotation, ocr_confidence=pt.confidence, masked_text=mt,
                                    image_findings={"id_document": is_id, "notes": pt.notes}))
            masked_fields = self._mask_fields(f)
            job = link.jobs[0] if len(link.jobs) == 1 else None
            s = self.ship.get(job) if job else None
            warns = list(link.warnings)
            if x.low_confidence:
                warns.append("low OCR confidence: values may be wrong")
            if len(link.jobs) > 1:
                warns.append(f"document matches several jobs: {link.jobs}")
            doc = Document(doc_id=doc_id, source_kind="shipment_doc", source_file=x.source_file, doc_type=x.doc_type,
                           page_start=x.pages[0], page_end=x.pages[-1], sha256=x.sha256, is_scanned=x.is_scanned,
                           privacy_status="blocked_id_document" if is_id else "masked", contains_id_document=is_id,
                           shipment_id=s.id if s else None, link_method=method if s else "none",
                           link_confidence=link.confidence if s else "none", extracted=masked_fields, warnings=warns)
            db.add(doc)
            self.report.counts[f"doc_{x.doc_type}"] += 1
            if s:
                per_job_docs[job].append((x, doc_id))
                if not is_id:
                    self.add_ev(db, job, source_type="document", source_ref=f"{x.source_file} p.{x.pages[0]}",
                                document_id=doc_id, page=x.pages[0], event_type=f"document_{x.doc_type.lower()}",
                                excerpt=f"{x.doc_type} {self._doc_summary(x.doc_type, masked_fields)}",
                                event_date=f.get("date") or f.get("submitted") or f.get("issue_date"),
                                verification="uncertain" if x.low_confidence else "verified", link_method=method,
                                source_hash=x.sha256)
                if x.doc_type == "NOTICE":
                    r = er.match_rule(x.text, er.EMAIL_RULES, s.direction)
                    if r and r.cause:
                        self.add_ev(db, job, source_type="document", source_ref=f"{x.source_file} p.{x.pages[0]}",
                                    document_id=doc_id, page=x.pages[0], event_type=r.event_type,
                                    excerpt="Notice: " + " ".join(masked_pages)[:300], cause=r.cause, signal="cause",
                                    event_date=_doc_date(x.text), verification="uncertain" if x.low_confidence else "verified",
                                    link_method=method, source_hash=x.sha256)
                if x.doc_type == "PERMIT" and (f.get("status") or "").upper() == "PENDING":
                    self.add_ev(db, job, source_type="document", source_ref=f"{x.source_file} p.{x.pages[0]}",
                                document_id=doc_id, page=x.pages[0], event_type="permit_application_pending",
                                excerpt=f"Permit application {f.get('permit_no')} status PENDING",
                                cause="permit_pending" if s.direction == "import" else "export_permit_pending",
                                signal="cause", field_="Status", source_hash=x.sha256)
            else:
                self.report.counts["docs_unlinked"] += 1
        self.report.counts["documents"] = n
        db.flush()
        for job, docs in per_job_docs.items():
            self._mismatches(db, job, docs)

    def _party_key(self, f: dict, dtype: str, text_: str = "") -> set[str]:
        """Customer keys that appear on the document (named party field, or anywhere in the
        text for OCR layouts where the field could not be isolated)."""
        from rapidfuzz import fuzz

        keys = {v for v in self.idx.job_customer_key.values() if v}
        found = set()
        for fld in ("buyer", "seller", "consignee", "shipper", "applicant", "party"):
            name = f.get(fld)
            if name:
                k = normalize_company(name)
                best = max(keys, key=lambda x: fuzz.ratio(x, k), default=None)
                if best and fuzz.ratio(best, k) >= 85:
                    found.add(best)
        if not found and text_:
            low = normalize_company(text_)
            for k in keys:
                if len(k) >= 8 and fuzz.partial_ratio(k, low) >= 92:
                    found.add(k)
        return found

    def _mask_fields(self, f: dict) -> dict:
        out = {}
        for k, v in f.items():
            if k in ("shipper", "consignee", "seller", "buyer", "party", "applicant", "deliver_to") and v:
                out[k] = self.vault.token_for("ORG", v) if v not in NOT_PERSONAL_ORGS else v
            elif isinstance(v, (date,)):
                out[k] = v.isoformat()
            elif isinstance(v, Decimal):
                out[k] = str(v)
            elif isinstance(v, list):
                out[k] = [self._mask_fields(i) if isinstance(i, dict) else i for i in v]
            elif isinstance(v, str):
                out[k] = self.mask(v)
            else:
                out[k] = v
        return out

    @staticmethod
    def _doc_summary(dt: str, f: dict) -> str:
        keys = {"BL": ["bl_no", "vessel", "voyage", "packages", "gross_kg", "description"],
                "INV": ["invoice_no", "total_qty", "description"], "PL": ["invoice_ref", "packages", "gross_kg"],
                "K1": ["declaration_no", "hs_code", "quantity", "status"], "K2": ["declaration_no", "hs_code", "status"],
                "PERMIT": ["permit_type", "permit_no", "status"], "DO": ["do_no", "date"]}.get(dt, [])
        return "; ".join(f"{k}={f.get(k)}" for k in keys if f.get(k) not in (None, ""))

    # ------------------------------------------------------------------ 7. mismatches
    def _mismatches(self, db, job, docs):
        from backend.services.mismatch_detector import compare_documents

        s = self.ship[job]
        results = compare_documents(s.direction, [(x.doc_type, did, x.pages[0], x.fields) for x, did in docs],
                                    container_list=[c for c, js in self.idx.container_to_jobs.items() if job in js])
        for r in results:
            va, vb = r["value_a"], r["value_b"]
            if r["field"] in ("consignee", "shipper_exporter"):
                va = self.vault.token_for("ORG", va) if va else ""
                vb = self.vault.token_for("ORG", vb) if vb else ""
            db.add(DocumentMismatch(shipment_id=s.id, field=r["field"], status=r["status"], severity=r["severity"],
                                    doc_a=r["doc_a"], page_a=r["page_a"], value_a=str(va)[:250], doc_b=r["doc_b"],
                                    page_b=r["page_b"], value_b=str(vb)[:250], note=r["note"]))
            if r["status"] in ("confirmed", "possible"):
                self.add_ev(db, job, source_type="document", source_ref=f"{r['doc_a']} vs {r['doc_b']}",
                            document_id=r["doc_a"], page=r["page_a"], event_type="document_mismatch_detected",
                            excerpt=f"{r['field']} differs: {r['doc_a_type']}={va} vs {r['doc_b_type']}={vb}. {r['note']}",
                            cause="document_mismatch" if s.direction == "import" else "k2_query",
                            signal="cause" if r["status"] == "confirmed" else "info", field_=r["field"],
                            verification="verified" if r["status"] == "confirmed" else "uncertain")
                self.report.counts[f"mismatch_{r['status']}"] += 1

    # ------------------------------------------------------------------ 8. structured events
    def _table_events(self, db):
        for r in self.cusref.records:
            job = r["JOBNO"]
            if job not in self.ship:
                continue
            ref = f"SE16_CUSREF:{job}"
            if r["SUBMITDT"]:
                self.add_ev(db, job, source_type="export", source_ref=ref, event_type="declaration_submitted",
                            excerpt=f"{r['FORMTYPE']} {r['FORMNO']} submitted (status {r['CUSSTATUS']})",
                            event_date=r["SUBMITDT"], field_="SUBMITDT")
            if r["APPRDT"]:
                self.add_ev(db, job, source_type="export", source_ref=ref, event_type="customs_approved",
                            excerpt=f"{r['FORMTYPE']} approved/released by Customs (CUSSTATUS={r['CUSSTATUS']})",
                            event_date=r["APPRDT"], signal="resolution", field_="APPRDT")
            elif r["CUSSTATUS"] == "SUB":
                self.add_ev(db, job, source_type="export", source_ref=ref, event_type="customs_not_approved",
                            excerpt=f"{r['FORMTYPE']} {r['FORMNO']} status SUB: not yet approved by Customs",
                            event_date=None, field_="CUSSTATUS")
            if r["DUTYMYR"] and r["DUTYMYR"] > 0 and r["CUSSTATUS"] == "SUB":
                self.add_ev(db, job, source_type="export", source_ref=ref, event_type="duty_assessed_open",
                            excerpt=f"Duty/tax MYR {r['DUTYMYR']} assessed on a declaration not yet released",
                            field_="DUTYMYR")
        for r in self.prmmst.records:
            job = r["JOBNO"]
            if job not in self.ship:
                continue
            s = self.ship[job]
            ref = f"SE16_PRMMST:{r['PRMNO']}"
            self.add_ev(db, job, source_type="export", source_ref=ref, event_type="permit_applied",
                        excerpt=f"{r['PRMTYPE']} {r['PRMNO']} applied", event_date=r["APPLDT"], field_="APPLDT")
            if r["STATUS"] == "APR" and r["APPRDT"]:
                self.add_ev(db, job, source_type="export", source_ref=ref, event_type="permit_approved",
                            excerpt=f"{r['PRMTYPE']} {r['PRMNO']} approved", event_date=r["APPRDT"],
                            signal="resolution", field_="APPRDT")
            elif r["STATUS"] == "PND":
                self.add_ev(db, job, source_type="export", source_ref=ref, event_type="permit_pending_table",
                            excerpt=f"{r['PRMTYPE']} {r['PRMNO']} status PND (pending, no approval date)",
                            cause="permit_pending" if s.direction == "import" else "export_permit_pending",
                            signal="cause", field_="STATUS")
        cont_by_job = defaultdict(list)
        for c in self.containers.records:
            cont_by_job[c["job_no"]].append(c)
        for job, cs in cont_by_job.items():
            if job not in self.ship:
                continue
            s_ = self.ship[job]
            disch = min([c["discharge"] for c in cs if c["discharge"]], default=None)
            if s_.direction == "import" and disch and s_.eta_etd and (disch - s_.eta_etd).days >= 4:   # <4 days = normal schedule variation
                self.add_ev(db, job, source_type="export", source_ref=f"LEGACY_JOB_LIST+CONTAINER_LIST:{job}",
                            event_type="arrived_after_eta", cause="vessel_delay", signal="cause", event_date=disch,
                            excerpt=f"Discharged {disch.isoformat()}, {(disch - s_.eta_etd).days} days after the "
                                    f"ETA in the job list ({s_.eta_etd.isoformat()})", field_="DISCH vs ETA",
                            details={"days_late": (disch - s_.eta_etd).days})
            for key, et, lbl in (("discharge", "discharged", "discharged at Port Klang"),
                                 ("gate_out", "gate_out", "gate out (full delivery)" if job.startswith("IM") else "empty picked up from depot"),
                                 ("gate_in", "gate_in", "full container gated in at port"),
                                 ("empty_return", "empty_returned", "empty returned to depot")):
                dates = sorted({c[key] for c in cs if c[key]})
                for d in dates:
                    names = [c["container_no"] for c in cs if c[key] == d]
                    self.add_ev(db, job, source_type="export", source_ref=f"LEGACY_CONTAINER_LIST:{job}",
                                event_type=et, excerpt=f"{', '.join(names)} {lbl}", event_date=d,
                                field_=key.upper())
        for r in self.charges.records:
            if r["code"] in ("DEM", "DET", "STO", "CRD") and r["job_no"] in self.ship:
                self.add_ev(db, r["job_no"], source_type="export", source_ref=f"LEGACY_CHARGES:{r['job_no']}:{r['line_no']}",
                            event_type=f"charge_{r['code'].lower()}",
                            excerpt=f"{r['description']} MYR {r['amount_myr']} ({r['invoice_no']})",
                            event_date=r["posted"], field_="AMOUNT")


def _doc_date(t: str):
    from backend.ingestion.normalizer import parse_date

    m = re.search(r"(\d{2}/\d{2}/\d{4})", t or "")
    if m:
        return parse_date(m.group(1))
    m = re.search(r"(\d{1,2})\s*(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\s*(2026)", (t or "").upper())
    return parse_date(f"{m.group(1)} {m.group(2)} {m.group(3)}") if m else None


def run_ingestion() -> IngestReport:
    return Ingestor().run()
