"""Read-only checks against the live OpenCode server. Run with RCP_LIVE=1."""

import json
import os
from pathlib import Path

import pytest

from research_control_plane.backends.opencode import OpenCodeBackend
from research_control_plane.config import Config

pytestmark = [pytest.mark.live, pytest.mark.skipif(os.environ.get("RCP_LIVE") != "1", reason="RCP_LIVE=1 not set")]
PINNED = Path(__file__).parents[1] / "contract/opencode-2.6.5-openapi.json"


@pytest.fixture(scope="module")
def backend():
    return OpenCodeBackend(Config.load()["opencode"])


def test_identity_is_loopback_v265(backend):
    ident = backend.identity()
    assert ident["version"] == "2.6.5"
    assert ident["base_url"].startswith("http://127.0.0.1:")


def test_live_schema_matches_pinned_contract(backend):
    live = backend.request("GET", "/openapi.json", unwrap=False)
    pinned = json.loads(PINNED.read_text())
    used = ["/api/session", "/api/session/{sessionID}", "/api/session/{sessionID}/prompt",
            "/api/session/{sessionID}/model", "/api/session/{sessionID}/interrupt", "/api/session/active",
            "/api/session/{sessionID}/permission", "/api/session/{sessionID}/message",
            "/api/session/{sessionID}/inbox", "/api/skill", "/api/model", "/api/info"]
    for path in used:
        assert live["paths"][path] == pinned["paths"][path], path
    for name in ("Session.ID", "Session.Message.ID", "Session.Info", "Permission.Rule", "Permission.Ruleset"):
        assert live["components"]["schemas"][name] == pinned["components"]["schemas"][name], name


def test_default_and_fallback_models_listed(backend):
    refs = {f"{m['providerID']}/{m['id']}": m for m in backend.list_models()}
    assert refs["claude-agent/opus"]["status"] == "active"
    fallback = Config.load()["models"].get("fallback")
    assert fallback is None or fallback in refs
    assert all("settings" not in m for m in refs.values())


def test_sessions_listable(backend):
    assert isinstance(backend.list_sessions(limit=5), list)
