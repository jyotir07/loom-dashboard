"""The HTTP layer: window parsing, parameter clamping, and request validation.

Aggregation correctness is covered in test_metrics.py; these tests only check
what app.py adds on top. No test here reaches a real provider.
"""

from __future__ import annotations

import logging

import pytest

import app as appmod
import metrics


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "0")
    logger = logging.getLogger("loom")
    before = (list(logger.handlers), logger.level, logger.propagate)

    flask_app = appmod.create_app(str(tmp_path / "events.db"))
    yield flask_app.test_client()

    flask_app.config["DEMO"].stop()
    flask_app.config["SINK"].close()
    logger.handlers, logger.level, logger.propagate = before


def _record_kwargs(monkeypatch, name):
    """Replace a metrics function with one that records its kwargs."""
    calls = []

    def fake(sink, **kwargs):
        calls.append(kwargs)
        return []

    monkeypatch.setattr(metrics, name, fake)
    return calls


# --- window -----------------------------------------------------------------

@pytest.mark.parametrize("route", [
    "/api/snapshot",
    "/api/metrics/summary",
    "/api/metrics/providers",
    "/api/metrics/timeseries",
    "/api/metrics/tokens",
    "/api/metrics/retries",
])
def test_unknown_window_is_rejected(client, route):
    resp = client.get(route, query_string={"window": "fortnight"})

    assert resp.status_code == 400
    body = resp.get_json()
    assert "fortnight" in body["error"]
    assert "24h" in body["valid"]


def test_unrelated_value_error_is_not_reported_as_bad_window(client, monkeypatch):
    def broken(sink, **kwargs):
        raise ValueError("boom")

    monkeypatch.setattr(metrics, "provider_health", broken)

    resp = client.get("/api/metrics/providers")

    assert resp.status_code == 500
    assert b"unknown window" not in resp.data


def test_default_window_is_24h(client):
    resp = client.get("/api/snapshot")

    assert resp.status_code == 200
    assert resp.get_json()["window"] == "24h"


def test_every_valid_window_is_accepted(client):
    for key in appmod.queries.WINDOWS:
        resp = client.get("/api/snapshot", query_string={"window": key})
        assert resp.status_code == 200, key


# --- clamping ---------------------------------------------------------------

@pytest.mark.parametrize("asked, used", [("0", 1), ("-5", 1), ("9999", 500), ("abc", 50)])
def test_tail_limit_is_clamped(client, monkeypatch, asked, used):
    calls = _record_kwargs(monkeypatch, "tail")

    client.get("/api/logs/tail", query_string={"n": asked})

    assert calls[0]["limit"] == used


def test_tail_passes_after_id(client, monkeypatch):
    calls = _record_kwargs(monkeypatch, "tail")

    client.get("/api/logs/tail", query_string={"after_id": "42"})

    assert calls[0]["after_id"] == 42


@pytest.mark.parametrize("asked, used", [("0", 1), ("9999", 100), ("abc", 8)])
def test_retries_limit_is_clamped(client, monkeypatch, asked, used):
    calls = _record_kwargs(monkeypatch, "recent_retries")

    client.get("/api/metrics/retries", query_string={"n": asked})

    assert calls[0]["limit"] == used


@pytest.mark.parametrize("asked, used", [("0", 1), ("9999", 500), ("abc", appmod.CHART_BUCKETS)])
def test_timeseries_buckets_are_clamped(client, monkeypatch, asked, used):
    calls = _record_kwargs(monkeypatch, "timeseries")

    client.get("/api/metrics/timeseries", query_string={"buckets": asked})

    assert calls[0]["buckets"] == used


# --- playground validation --------------------------------------------------

@pytest.mark.parametrize("body", [None, {}, {"prompt": ""}, {"prompt": "   "}])
def test_playground_requires_a_prompt(client, body):
    resp = client.post("/api/playground", json=body)

    assert resp.status_code == 400
    assert resp.get_json()["error"] == "prompt is required"


def test_playground_rejects_provider_without_key(client, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    resp = client.post("/api/playground", json={"prompt": "hi", "provider": "openai"})

    assert resp.status_code == 400
    assert "OPENAI_API_KEY" in resp.get_json()["error"]


def test_playground_key_check_uses_env_overrides(client, monkeypatch):
    monkeypatch.delenv("MOONSHOT_API_KEY", raising=False)

    resp = client.post("/api/playground", json={"prompt": "hi", "provider": "kimi"})

    assert resp.status_code == 400
    assert "MOONSHOT_API_KEY" in resp.get_json()["error"]


# --- demo control -----------------------------------------------------------

def test_demo_start_and_stop_report_changes(client):
    assert client.post("/api/demo/start").get_json() == {"running": True, "changed": True}
    assert client.post("/api/demo/start").get_json() == {"running": True, "changed": False}
    assert client.get("/api/snapshot").get_json()["demo_running"] is True

    assert client.post("/api/demo/stop").get_json() == {"running": False, "changed": True}
    assert client.post("/api/demo/stop").get_json() == {"running": False, "changed": False}
    assert client.get("/api/snapshot").get_json()["demo_running"] is False
