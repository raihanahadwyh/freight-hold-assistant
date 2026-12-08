"""Leak test: no personal value reaches prompts, model payloads/responses, embeddings,
model-facing stores, outputs or logs; no image bytes are sent to a model."""


def test_leak_report_passes(loaded_db):
    from backend.privacy.leak_test import run
    from backend.privacy.vault import load_known_entities

    load_known_entities()
    r = run(write_report=False)
    failed = {k: v["leaks"] for k, v in r["areas"].items() if v["leaks"]}
    assert failed == {}, failed
    assert r["model_calls_recorded"] > 0
    assert r["image_tests"]["images_sent_to_model"] == 0
    assert r["image_tests"]["withheld_text"] == r["image_tests"]["id_card_pages"] > 0


def test_llm_payload_is_checked_before_sending(loaded_db):
    import pytest

    from backend.integrations.llm_client import LLMClient
    from backend.privacy.gateway import PrivacyBlocked

    sent = []
    c = LLMClient(transport=lambda p: sent.append(p))
    with pytest.raises(PrivacyBlocked):
        c.complete_json("t", "procedures_qa", {"question": "call Lim Siew Lan at +60 12-555 7531"})
    assert sent == []          # nothing left the process


def test_model_output_with_personal_data_is_blocked(loaded_db):
    import json

    import pytest

    from backend.integrations.llm_client import LLMClient
    from backend.privacy.gateway import PrivacyBlocked

    def bad(payload):
        return {"choices": [{"message": {"content": json.dumps({"reply": "Call 012-555 7531 now"})}}], "usage": {}}

    with pytest.raises(PrivacyBlocked):
        LLMClient(transport=bad).complete_json("t", "customer_reply", {"q": "status"})


def test_degradation_when_model_down(loaded_db):
    """Model unavailable -> deterministic fallback; investigation and D&D still work."""
    import httpx

    from backend.integrations import llm_client
    from backend.rag.answer import answer

    def down(payload):
        raise httpx.ConnectError("down")

    old = llm_client.get_llm()
    llm_client.set_llm(llm_client.LLMClient(transport=down))
    try:
        r = answer("What do we do when an import permit is pending?")
        assert not r["no_match"] and r["citations"] and "extractive" in r["mode"]
    finally:
        llm_client.set_llm(old)
