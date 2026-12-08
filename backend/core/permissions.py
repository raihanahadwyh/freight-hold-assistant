"""Role-based permission matrix (least privilege). Checked on the server for every
protected endpoint; the Streamlit screens only mirror it.

Deviation from the blueprint matrix (documented in docs/security.md):
  * Operations may *reply* (send an approved draft) only for tickets assigned to them.
  * Supervisor may also edit drafts (approving implies the right to correct wording).
  * Admin cannot approve, reject, edit or send replies and cannot see ticket contents
    (only counts), because administration needs no customer data.
  * Re-identification (seeing real names behind tokens) is limited to operations and
    supervisors, and only for shipments/tickets they may access; every reveal is audited.
"""
from __future__ import annotations

PERMISSIONS: dict[str, set[str]] = {
    "operations": {
        "tickets.view_assigned", "tickets.view_unassigned", "drafts.view", "drafts.generate", "drafts.approve",
        "drafts.edit", "drafts.reject", "replies.send", "tickets.close", "tickets.manual_reply",
        "shipments.view", "shipments.investigate", "documents.view_masked", "documents.view_original",
        "rag.query", "staff_chat.use", "dashboard.view", "audit.view_own", "privacy.reidentify",
        "notifications.view",
    },
    "supervisor": {
        "tickets.view_all", "tickets.view_assigned", "tickets.view_unassigned", "tickets.reassign",
        "drafts.view", "drafts.generate", "drafts.approve", "drafts.edit", "drafts.reject", "replies.send",
        "tickets.close", "tickets.manual_reply", "shipments.view", "shipments.investigate",
        "documents.view_masked", "documents.view_original", "rag.query", "staff_chat.use", "dashboard.view",
        "dashboard.supervisor", "audit.view_all", "approvals.history", "privacy.reidentify", "notifications.view",
    },
    "admin": {
        "users.manage", "telegram.link", "procedures.manage", "settings.manage", "dashboard.view",
        "audit.view_admin", "rag.query", "staff_chat.use", "documents.view_masked", "ingestion.run",
    },
}


def has_perm(role: str, perm: str) -> bool:
    return perm in PERMISSIONS.get(role, set())


def can_view_ticket(user, ticket) -> bool:
    if has_perm(user.role, "tickets.view_all"):
        return True
    if user.role == "operations":
        return ticket.assigned_to in (None, user.id)
    return False


def can_act_on_ticket(user, ticket) -> bool:
    """Approve/edit/reject/send: operations only on tickets assigned to them (or unassigned,
    which assigns it to them); supervisors on any ticket; admins never."""
    if user.role == "supervisor":
        return True
    if user.role == "operations":
        return ticket.assigned_to in (None, user.id)
    return False
