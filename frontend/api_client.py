"""Thin HTTP client for the FastAPI backend. The session token lives only in the
Streamlit server-side session state (never in the URL)."""
from __future__ import annotations

import os

import httpx
import streamlit as st

API = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000/api/v1")


class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"{status}: {detail}")
        self.status, self.detail = status, detail


def _headers():
    tok = st.session_state.get("token")
    return {"Authorization": f"Bearer {tok}"} if tok else {}


def call(method: str, path: str, **kw):
    try:
        r = httpx.request(method, API + path, headers=_headers(), timeout=60, **kw)
    except httpx.HTTPError:
        raise ApiError(503, "backend unavailable")
    if r.status_code == 401 and path != "/auth/login":
        st.session_state.clear()
        raise ApiError(401, "session expired - please sign in again")
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except Exception:
            detail = r.text[:200]
        raise ApiError(r.status_code, str(detail))
    if r.headers.get("content-type", "").startswith("image/"):
        return r.content
    return r.json()


def get(path, **kw):
    return call("GET", path, **kw)


def post(path, json=None, **kw):
    return call("POST", path, json=json, **kw)


def patch(path, json=None):
    return call("PATCH", path, json=json)


def delete(path):
    return call("DELETE", path)
