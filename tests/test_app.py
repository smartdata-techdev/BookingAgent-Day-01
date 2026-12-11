"""Tests for FastAPI Chat Web UI endpoints and Gemini tool-calling loop."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from google.genai import errors as genai_errors
import pytest
from fastapi.testclient import TestClient

import app as web_app


@pytest.fixture(autouse=True)
def isolated_app_env(tmp_path, monkeypatch):
    """Isolate SQLite DB, session store, and mock weather for every test."""
    monkeypatch.setenv("BOOKING_DB_PATH", str(tmp_path / "app_test.db"))
    monkeypatch.setenv("USE_MOCK_WEATHER", "true")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key-for-unit-tests")
    web_app.sessions.clear()


def test_serves_chat_ui_and_health():
    client = TestClient(web_app.app)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "Booking Concierge" in index_resp.text
    assert "Hotel rule: forecast" not in index_resp.text

    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    health_data = health_resp.json()
    assert health_data["status"] == "ok"
    assert "min_date" in health_data
    assert "max_date" in health_data
    assert "09:00 - 10:00" in health_data["time_slots"]

    slots_resp = client.get(
        "/api/slots",
        params={
            "hospital": "Apollo Care Hospital",
            "department": "Cardiology",
            "date": (date.today() + timedelta(days=2)).isoformat(),
        },
    )
    assert slots_resp.status_code == 200
    assert "14:00 - 15:00" in slots_resp.json()["available_slots"]


def test_sessions_and_bookings_endpoints():
    client = TestClient(web_app.app)

    created = client.post("/api/sessions", json={"title": "Trip Planning"})
    assert created.status_code == 200
    session_id = created.json()["id"]

    listed = client.get("/api/sessions")
    assert listed.status_code == 200
    assert len(listed.json()["sessions"]) == 1

    fetched = client.get(f"/api/sessions/{session_id}")
    assert fetched.status_code == 200
    assert fetched.json()["title"] == "Trip Planning"

    bookings = client.get("/api/bookings")
    assert bookings.status_code == 200
    assert bookings.json()["hotel_bookings"] == []
    assert bookings.json()["flight_bookings"] == []
    assert "Apollo Care Hospital" in bookings.json()["hospitals"]


def test_chat_executes_hotel_tool_and_updates_bookings(monkeypatch):
    """Simulate Gemini requesting get_weather_forecast + book_hotel via /api/chat."""

    check_in = (date.today() + timedelta(days=2)).isoformat()
    check_out = (date.today() + timedelta(days=4)).isoformat()

    class FakeChat:
        def __init__(self):
            self._step = 0
            self._history = []

        def send_message(self, message):
            self._step += 1
            if self._step == 1:
                return SimpleNamespace(
                    function_calls=[
                        SimpleNamespace(
                            name="book_hotel",
                            args={
                                "city": "Shimla",
                                "check_in_date": check_in,
                                "check_out_date": check_out,
                                "guest_name": "Neha",
                            },
                        )
                    ],
                    text=None,
                )
            self._history = [{"role": "user", "text": "Book Shimla"}, {"role": "model", "text": "Done"}]
            return SimpleNamespace(
                function_calls=[],
                text="Booked your hotel in Shimla (8.5°C < 15°C) with reference HTL-0001.",
            )

        def get_history(self, curated: bool = False):
            return list(self._history)

    class FakeChats:
        def create(self, **kwargs):
            return FakeChat()

    class FakeGenAIClient:
        def __init__(self):
            self.chats = FakeChats()

    monkeypatch.setattr(web_app, "get_genai_client", lambda: FakeGenAIClient())

    client = TestClient(web_app.app)
    resp = client.post(
        "/api/chat",
        json={"message": "Book a hotel in Shimla on 2026-12-15 for 2 nights for Neha"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "HTL-0001" in body["reply"]
    assert body["tool_events"][0]["tool"] == "book_hotel"
    assert body["tool_events"][0]["result"]["status"] == "confirmed"
    assert len(body["bookings"]["hotel_bookings"]) == 1

    # Verify session saved both user and assistant messages
    sess_resp = client.get(f"/api/sessions/{body['session_id']}")
    assert sess_resp.status_code == 200
    assert len(sess_resp.json()["messages"]) == 2

    # Verify deleting session works
    del_resp = client.delete(f"/api/sessions/{body['session_id']}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/sessions/{body['session_id']}").status_code == 404


def test_chat_whitespace_and_unrelated_message(monkeypatch):
    class FakeChat:
        def send_message(self, message):
            return SimpleNamespace(
                function_calls=[],
                text="I specialize in hotel bookings, flight tickets, and hospital appointments. Would you like help with one of those?",
            )

        def get_history(self, curated: bool = False):
            return []

    class FakeChats:
        def create(self, **kwargs):
            return FakeChat()

    class FakeGenAIClient:
        def __init__(self):
            self.chats = FakeChats()

    monkeypatch.setattr(web_app, "get_genai_client", lambda: FakeGenAIClient())

    client = TestClient(web_app.app)
    empty_resp = client.post("/api/chat", json={"message": "   "})
    assert empty_resp.status_code == 422

    unrelated_resp = client.post("/api/chat", json={"message": "Write me a poem about cats"})
    assert unrelated_resp.status_code == 200
    assert unrelated_resp.json()["tool_events"] == []
    assert "hotel" in unrelated_resp.json()["reply"].lower()


def test_friendly_error_messages_on_api_failures(monkeypatch):
    class FailingChat:
        def send_message(self, message):
            raise genai_errors.APIError(
                429,
                {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
                None,
            )

    class FakeChats:
        def create(self, **kwargs):
            return FailingChat()

    class FakeGenAIClient:
        def __init__(self):
            self.chats = FakeChats()

    monkeypatch.setattr(web_app, "get_genai_client", lambda: FakeGenAIClient())

    client = TestClient(web_app.app)
    resp = client.post("/api/chat", json={"message": "Hi"})
    assert resp.status_code == 429
    detail = resp.json()["detail"]
    assert "wait a few seconds" in detail.lower()
    assert "RESOURCE_EXHAUSTED" not in detail

