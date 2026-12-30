"""The shared desk model stays simulated until a Claude probe succeeds."""

import ast
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from veytrix_api.claude_provider import converse, mock_line, probe, reset, speak

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _clear(monkeypatch: pytest.MonkeyPatch) -> None:
    reset()
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_missing_key_is_simulated_and_does_not_call_out() -> None:
    called = False

    def transport(_system: str, _user: str):
        nonlocal called
        called = True
        return 200, {"content": [{"type": "text", "text": "ready"}]}

    status = probe()
    line = speak("SUPERVISOR-01")

    assert called is False
    assert status.credential_present is False
    assert status.claude == "disconnected"
    assert status.connected is False
    assert status.speech_origin == "simulated"
    assert line.origin == "simulated"
    assert line.origin != "model_generated"
    assert "No model was called." in line.text
    assert "Roads" in line.text


def test_successful_probe_marks_speech_model_generated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-a-real-secret")
    systems: list[str] = []

    def transport(system: str, user: str):
        systems.append(system)
        if "ready" in user:
            return 200, {
                "id": "msg_probe",
                "model": "claude-haiku-4-5",
                "content": [{"type": "text", "text": "ready"}],
            }
        return 200, {
            "id": "msg_speak",
            "model": "claude-haiku-4-5",
            "content": [{"type": "text", "text": "Reading the local research notes."}],
        }

    status = probe(transport)
    roads = speak("SUPERVISOR-01", transport)
    futures = speak("FUTURES-01", transport)

    assert status.connected is True
    assert status.claude == "connected"
    assert roads.origin == "model_generated"
    assert any("Roads" in system and "grant permissions" in system for system in systems)
    assert futures.origin == "model_generated"
    assert futures.text == "Reading the local research notes."
    assert "test-key" not in roads.text
    assert "test-key" not in futures.text


def test_failed_probe_stays_disconnected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-a-real-secret")

    def transport(_system: str, _user: str):
        raise __import__("veytrix_api.claude_provider", fromlist=["ClaudeError"]).ClaudeError(
            "HTTPError:401"
        )

    status = probe(transport)
    line = speak("RISK-01", transport)

    assert status.connected is False
    assert status.claude == "disconnected"
    assert status.error_class == "HTTPError:401"
    assert line.origin == "simulated"
    assert line.origin != "model_generated"
    assert "Aegis" in mock_line("RISK-01")


def test_converse_without_a_key_is_not_model_generated() -> None:
    spoken = converse(
        "RESEARCH-01",
        "What are you working on?",
        facts="No task is assigned to Astra.",
    )

    assert spoken.origin != "model_generated"
    assert spoken.origin == "simulated"
    assert spoken.text == ""
    assert spoken.error_class == "missing_key"
    assert spoken.connected is False


def test_converse_uses_the_founder_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-a-real-secret")
    seen: list[str] = []

    def transport(_system: str, user: str):
        seen.append(user)
        return 200, {
            "id": "msg_test_1",
            "model": "claude-haiku-4-5",
            "usage": {"input_tokens": 4, "output_tokens": 2},
            "content": [{"type": "text", "text": "No task is assigned to me."}],
        }

    spoken = converse(
        "RESEARCH-01",
        "What are you working on?",
        facts="No task is assigned to Astra.",
        transport=transport,
    )

    assert seen == ["What are you working on?"]
    assert spoken.origin == "model_generated"
    assert spoken.text == "No task is assigned to me."
    assert spoken.model == "claude-haiku-4-5"
    assert spoken.provider_message_id == "msg_test_1"
    assert spoken.input_tokens == 4
    assert "test-key" not in spoken.text


def test_a_completion_without_a_provider_id_is_not_model_generated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-a-real-secret")

    def transport(_system: str, _user: str):
        return 200, {"content": [{"type": "text", "text": "No task is assigned to me."}]}

    spoken = converse(
        "RESEARCH-01",
        "What are you working on?",
        facts="No task is assigned.",
        transport=transport,
    )

    assert spoken.origin != "model_generated"
    assert spoken.error_class == "missing_provider_id"
    assert spoken.text == ""


def test_invented_market_claim_is_not_stored_as_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-a-real-secret")

    def transport(_system: str, _user: str):
        return 200, {"content": [{"type": "text", "text": "The NVIDIA share price is $100."}]}

    spoken = converse(
        "RESEARCH-01",
        "What are you working on?",
        facts="No task is assigned.",
        transport=transport,
    )

    assert spoken.origin != "model_generated"
    assert spoken.error_class == "unsupported_claim"
    assert spoken.text == ""


def test_provider_has_no_trading_imports() -> None:
    banned = {"alpaca", "httpx", "veytrix_ai", "veytrix_quant"}
    path = ROOT / "services" / "api" / "veytrix_api" / "claude_provider.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in banned
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in banned
    source = path.read_text(encoding="utf-8")
    assert '"tools"' not in source
    assert "Mac01Engine" not in source


def test_network_budget_expires_after_rolling_24_hours(monkeypatch: pytest.MonkeyPatch) -> None:
    from veytrix_api import claude_provider as provider

    clock = [1_000_000.0]
    requests = []
    monkeypatch.setattr(provider, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-a-real-secret")

    def unavailable(request, *, timeout):
        requests.append(request)
        raise urllib.error.URLError("mock outage")

    monkeypatch.setattr(provider.urllib.request, "urlopen", unavailable)

    def attempt():
        # Exercise the process guard separately from the real-Postgres shared
        # reservation tests in test_language_status.py.
        return next(
            value
            for kind, value in provider._stream_converse(
                "RESEARCH-01", "Status", facts="Stored note count is zero."
            )
            if kind == "final"
        )

    for index in range(5):
        clock[0] = 1_000_000.0 + index
        spoken = attempt()
        assert spoken.error_class == "URLError"
        assert spoken.networked is True
    denied = attempt()
    assert denied.error_class == "budget_exhausted"
    assert denied.networked is False
    assert len(requests) == 5
    clock[0] = 1_000_000.0 + provider.BUDGET_WINDOW_SECONDS - 1
    assert provider._reserve_call() is False
    clock[0] += 1
    allowed = attempt()
    assert allowed.networked is True
    assert len(requests) == 6
    # Only the oldest reservation expired; this is not a full daily reset.
    assert provider._reserve_call() is False
    assert provider.SPEND_CAP_USD == 0.05
    assert provider.MAX_CALLS == 6


def test_concurrent_requests_share_the_existing_five_cent_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from veytrix_api import claude_provider as provider

    monkeypatch.setattr(provider, "time", SimpleNamespace(monotonic=lambda: 1_000_000.0))
    with ThreadPoolExecutor(max_workers=12) as executor:
        allowed = list(executor.map(lambda _: provider._reserve_call(), range(30)))
    assert sum(allowed) == 5
