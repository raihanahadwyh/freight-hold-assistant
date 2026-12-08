"""LangGraph workflow for a customer Telegram message.

receive -> validate -> guard_input -> classify_intent -> resolve_shipment (ownership)
  -> [unlinked sender]            -> generic reply (no details, not even existence)
  -> [injection / PII request / dispute / unclear reference] -> manual hand-over (no draft)
  -> [not owned / not found]      -> generic "not found" reply (same wording either way)
  -> retrieve_evidence -> retrieve_procedures -> retrieve_cases -> assess_evidence
       -> [insufficient] -> manual hand-over with reason
       -> generate_draft (LLM or template) -> validate -> PENDING_REVIEW (a person decides)

The graph never sends anything: it has no send tool. Saving the result and the state
change are done by the caller (ticket_service) in one transaction.
"""
from __future__ import annotations

from langgraph.graph import END, StateGraph

from backend.agents import nodes
from backend.agents.state import AgentState

GRAPH_VERSION = "agent-graph@1.2"


def _route_after_resolve(state) -> str:
    f = state.get("flags") or {}
    if not state.get("is_linked_sender"):
        if f.get("injection") or f.get("pii_request"):
            return "manual"
        return "generic_unlinked"
    if f.get("injection") or f.get("pii_request"):
        return "manual"
    if f.get("dispute"):
        return "manual"
    if not state.get("identifiers"):
        return "manual"
    if state.get("handover_reason"):
        return "manual"
    if not state.get("customer_authorized"):
        return "generic_not_found"
    return "evidence"


def _route_after_assess(state) -> str:
    return "draft" if state.get("evidence_sufficient") else "manual"


def _manual(state):
    f = state.get("flags") or {}
    if f.get("injection"):
        reason = "message tries to give the system instructions (POL-02 s.5.1)"
    elif f.get("pii_request"):
        reason = "message asks for personal data (POL-02 s.5.1)"
    elif f.get("dispute"):
        reason = "complaint about money / dispute / legal wording (POL-02 s.5.1)"
    elif state.get("is_linked_sender") and not state.get("identifiers"):
        reason = "unclear shipment reference: no job, B/L or container number (POL-02 s.5.1)"
    else:
        reason = state.get("handover_reason")
    return nodes.manual_handover(state, reason)


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("validate_input", nodes.validate_input)
    g.add_node("guard_input", nodes.guard_input)
    g.add_node("classify_intent", nodes.classify_intent)
    g.add_node("resolve_shipment", nodes.resolve_shipment)
    g.add_node("retrieve_evidence", nodes.retrieve_evidence)
    g.add_node("retrieve_procedures", nodes.retrieve_procedures)
    g.add_node("retrieve_cases", nodes.retrieve_cases)
    g.add_node("assess_evidence", nodes.assess_evidence)
    g.add_node("generate_draft", nodes.generate_draft)
    g.add_node("manual", _manual)
    g.add_node("generic_unlinked", lambda s: nodes.generic_reply(s, "unlinked"))
    g.add_node("generic_not_found", lambda s: nodes.generic_reply(s, "not_found"))
    g.set_entry_point("validate_input")
    g.add_edge("validate_input", "guard_input")
    g.add_edge("guard_input", "classify_intent")
    g.add_edge("classify_intent", "resolve_shipment")
    g.add_conditional_edges("resolve_shipment", _route_after_resolve, {
        "manual": "manual", "generic_unlinked": "generic_unlinked", "generic_not_found": "generic_not_found",
        "evidence": "retrieve_evidence"})
    g.add_edge("retrieve_evidence", "retrieve_procedures")
    g.add_edge("retrieve_procedures", "retrieve_cases")
    g.add_edge("retrieve_cases", "assess_evidence")
    g.add_conditional_edges("assess_evidence", _route_after_assess, {"draft": "generate_draft", "manual": "manual"})
    g.add_edge("generate_draft", END)
    g.add_edge("manual", END)
    g.add_edge("generic_unlinked", END)
    g.add_edge("generic_not_found", END)
    return g.compile()


_graph = None


def run_agent(initial: dict) -> dict:
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph.invoke(initial)
