"""FastAPI web server and Gemini tool-calling chat backend for Smart Booking."""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field

from smart_booking_agent import db
from smart_booking_agent.tools import (
    book_appointment,
    book_flight,
    book_hotel,
    check_appointment_slots,
    get_booking_date_bounds,
    get_weather_forecast,
    list_hospitals_and_departments,
    list_my_bookings,
    search_available_hotels,
    search_flights,
    search_hospitals,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

# Load environment variables from project root or existing agent .env without overriding test/shell env
load_dotenv(BASE_DIR / ".env", override=False)
load_dotenv(BASE_DIR / "smart_booking_agent" / ".env", override=False)

TOOLS = [
    get_weather_forecast,
    search_available_hotels,
    book_hotel,
    search_flights,
    book_flight,
    search_hospitals,
    list_hospitals_and_departments,
    check_appointment_slots,
    book_appointment,
    list_my_bookings,
]
TOOL_MAP = {fn.__name__: fn for fn in TOOLS}


def get_model_name() -> str:
    """Return the configured Gemini model name."""
    return os.getenv("AGENT_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"


def build_system_instruction() -> str:
    """Build natural, concise system instructions with today's date and 15-day window."""
    min_d, max_d = get_booking_date_bounds()
    today = min_d.isoformat()
    max_date_str = max_d.isoformat()
    slots_preview = ", ".join(db.DAILY_TIME_SLOTS)
    return f"""
You are a friendly, intelligent travel & healthcare booking concierge. You help users with three services:
1. **Hotel bookings**
2. **Flight ticket bookings**
3. **Hospital appointment bookings**

Today's date is {today}. Bookings and searches are supported for the **next 15 days** ({today} to {max_date_str}).
Convert relative dates like "today", "tomorrow", or "next Monday" into YYYY-MM-DD when calling tools.

### How to Handle Conversations Naturally
- **Greetings & thanks** (e.g. "Hi", "Hello", "Thanks"): Reply warmly and briefly ask how you can help with a hotel, flight, or hospital appointment. Do NOT recite internal rules or policies upfront.
- **Unrelated or off-topic requests** (e.g. coding, trivia, math, general news, jokes): Politely let the user know you specialize only in hotel bookings, flight reservations, and hospital appointments, and ask if they'd like help with any of those. Do NOT attempt to answer unrelated topics or call tools for them.
- **Unclear or incomplete messages**: Ask one concise question for the missing details—never guess or fabricate bookings.
- **Memory**: Remember everything the user already told you in the conversation and only ask for what is still missing.

### 1. Hotel Bookings (Multi-day From & To)
- Collect the missing essentials first: **city**, **check-in (From) date**, and **check-out (To) date** (or number of nights; optional room class: `Standard`, `Deluxe`, `Suite`; guest name).
- When searching or booking, pass `check_in_date` and `check_out_date` (when provided) to `search_available_hotels(...)` or `book_hotel(...)`.
- Only mention the weather policy **during the hotel check/booking step** when reporting availability or if a booking is blocked (`>= 15°C`). If a destination is too warm (`>= 15°C`), explain it clearly and politely without lecturing, and offer to check another date or cooler city.
- When booked, summarize the hotel, room class, From–To dates, nights, and reference (`HTL-xxxx`).

### 2. Flight Bookings
- Collect missing essentials first: **origin**, **destination**, **departure date**, and **cabin class** (`economy`, `premium_economy`, `business`, `first`), plus optional time preference (`morning`, `afternoon`, `evening`, or `HH:MM`).
- Call `search_flights(...)` to present matching options cleanly (airline, flight number, time, class, seats, price).
- Call `book_flight(...)` once the user chooses a flight, and share the reference (`FLT-xxxx`).

### 3. Hospital Appointments (1-Hour Time Range Slots)
- Collect missing essentials first: **city** (or hospital name), **department**, **date**, and **1-hour time slot** (available 1-hour slots: {slots_preview}).
- When the user names a city, call `search_hospitals(city)` (or `search_hospitals(city, hospital_query=...)` if they ask for a specific hospital name like "Sohana Hospital").
- Call `check_appointment_slots(hospital, department, date, city)` before calling `book_appointment(...)`.
- Share the confirmed appointment details, 1-hour time range, and reference (`APT-xxxx`).

### Formatting
- Keep replies concise, warm, and scannable (use short bullet points when listing options).
- Never output raw JSON, internal tool names, or stack traces.
""".strip()


def get_genai_client() -> genai.Client:
    """Create a Google GenAI client from environment configuration."""
    api_key = (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key.startswith("your-"):
        raise HTTPException(
            status_code=400,
            detail=(
                "Missing or placeholder GOOGLE_API_KEY. Set a valid Google AI Studio key in "
                "smart_booking_agent/.env or .env and restart the server."
            ),
        )
    return genai.Client(api_key=api_key)


class SessionStore:
    """In-memory chat session store holding UI messages and Gemini history."""

    def __init__(self) -> None:
        self._sessions: dict[str, dict[str, Any]] = {}

    def create(self, title: str = "New Chat") -> dict[str, Any]:
        session_id = uuid.uuid4().hex[:12]
        now = datetime.now(timezone.utc).isoformat()
        session: dict[str, Any] = {
            "id": session_id,
            "title": title,
            "created_at": now,
            "updated_at": now,
            "messages": [],
            "gemini_history": [],
        }
        self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> dict[str, Any] | None:
        return self._sessions.get(session_id)

    def get_or_create(self, session_id: str | None) -> dict[str, Any]:
        if session_id:
            existing = self.get(session_id)
            if existing is not None:
                return existing
        return self.create()

    def list_summaries(self) -> list[dict[str, Any]]:
        ordered = sorted(
            self._sessions.values(),
            key=lambda item: item["updated_at"],
            reverse=True,
        )
        return [
            {
                "id": item["id"],
                "title": item["title"],
                "created_at": item["created_at"],
                "updated_at": item["updated_at"],
                "message_count": len(item["messages"]),
            }
            for item in ordered
        ]

    def delete(self, session_id: str) -> bool:
        return self._sessions.pop(session_id, None) is not None

    def clear(self) -> None:
        self._sessions.clear()


sessions = SessionStore()


class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str = Field(..., min_length=1, max_length=4000)


class CreateSessionRequest(BaseModel):
    title: str = Field(default="New Chat", max_length=80)


def _derive_session_title(message: str) -> str:
    cleaned = " ".join(message.strip().split())
    if len(cleaned) <= 42:
        return cleaned
    return f"{cleaned[:39]}..."


def _friendly_api_error(exc: genai_errors.APIError) -> tuple[int, str]:
    """Convert raw Gemini APIError exceptions into clean, user-facing messages."""
    code = exc.code if isinstance(exc.code, int) and 400 <= exc.code < 600 else 502
    raw_msg = (exc.message or str(exc)).lower()

    if code == 429 or "resource_exhausted" in raw_msg or "quota" in raw_msg:
        return (
            429,
            "I'm getting a lot of requests right now. Please wait a few seconds and try again.",
        )
    if code in (401, 403) or "api_key_invalid" in raw_msg or "api key not valid" in raw_msg:
        return (
            400,
            "Your Gemini API key appears invalid. Please check GOOGLE_API_KEY in your .env file.",
        )
    if code == 404 or "not_found" in raw_msg:
        return (
            502,
            "The configured Gemini model is unavailable. Please update AGENT_MODEL in your .env file.",
        )
    return (
        code,
        "I had trouble reaching the AI service just now. Please try again in a moment.",
    )


def run_chat_turn(
    session: dict[str, Any],
    user_message: str,
    client: genai.Client,
) -> tuple[str, list[dict[str, Any]]]:
    """Execute one user turn with Gemini and automatic Python tool execution."""
    config = types.GenerateContentConfig(
        system_instruction=build_system_instruction(),
        tools=TOOLS,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        temperature=0.3,
    )

    chat = client.chats.create(
        model=get_model_name(),
        config=config,
        history=list(session["gemini_history"]),
    )

    tool_events: list[dict[str, Any]] = []
    try:
        response = chat.send_message(user_message)
        max_tool_rounds = 8
        for _ in range(max_tool_rounds):
            function_calls = getattr(response, "function_calls", None) or []
            if not function_calls:
                break

            response_parts: list[types.Part] = []
            for call in function_calls:
                fn_name = call.name
                fn_args = dict(call.args) if call.args else {}
                tool_fn = TOOL_MAP.get(fn_name)
                if tool_fn is None:
                    result: dict[str, Any] = {
                        "status": "error",
                        "message": f"Unknown tool '{fn_name}'.",
                    }
                else:
                    try:
                        result = tool_fn(**fn_args)
                    except TypeError:
                        result = {
                            "status": "error",
                            "message": "Invalid parameters were provided for that action.",
                        }
                    except Exception as exc:  # pragma: no cover - defensive guard
                        result = {"status": "error", "message": str(exc)}

                tool_events.append(
                    {
                        "tool": fn_name,
                        "args": fn_args,
                        "result": result,
                    }
                )
                response_parts.append(
                    types.Part.from_function_response(
                        name=fn_name,
                        response=result,
                    )
                )

            response = chat.send_message(response_parts)
    except genai_errors.APIError as exc:
        status_code, friendly_msg = _friendly_api_error(exc)
        raise HTTPException(status_code=status_code, detail=friendly_msg) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail="An unexpected error occurred while generating a response. Please try again.",
        ) from exc

    reply_text = (getattr(response, "text", None) or "").strip()
    if not reply_text:
        reply_text = "I'm ready whenever you'd like to continue—let me know what you'd like to book."

    session["gemini_history"] = chat.get_history(curated=True)
    return reply_text, tool_events


app = FastAPI(
    title="Smart Booking Assistant",
    description="Context-aware hotel and hospital appointment booking chat app.",
)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    """Serve the chat web UI."""
    return FileResponse(STATIC_DIR / "index.html")


def derive_ui_widget(
    tool_events: list[dict[str, Any]],
    reply_text: str,
    user_text: str,
) -> dict[str, Any] | None:
    """Return an optional inline calendar/slot picker widget when the assistant needs dates/times."""
    min_d, max_d = get_booking_date_bounds()
    min_str = min_d.isoformat()
    max_str = max_d.isoformat()

    for evt in tool_events:
        if evt.get("tool") in {"book_hotel", "book_flight", "book_appointment"}:
            if (evt.get("result") or {}).get("status") == "confirmed":
                return None

    for evt in reversed(tool_events):
        if evt.get("tool") == "check_appointment_slots":
            res = evt.get("result") or {}
            if res.get("status") == "ok":
                return {
                    "type": "appointment_datetime",
                    "min_date": min_str,
                    "max_date": max_str,
                    "default_date": res.get("date", min_str),
                    "slots": res.get("available_slots", db.DAILY_TIME_SLOTS),
                    "hospital": res.get("hospital", ""),
                    "department": res.get("department", ""),
                }

    lower_reply = reply_text.lower()
    lower_user = user_text.lower()
    asks_for_date_or_time = any(
        kw in lower_reply
        for kw in (
            "which date",
            "what date",
            "check-in",
            "check-out",
            "time slot",
            "preferred date",
            "departure date",
            "dates would you",
            "which time",
            "date would you",
            "from and to",
        )
    )
    if not asks_for_date_or_time:
        return None

    if any(kw in lower_reply or kw in lower_user for kw in ("hospital", "appointment", "department", "cardiology", "slot")):
        return {
            "type": "appointment_datetime",
            "min_date": min_str,
            "max_date": max_str,
            "default_date": min_str,
            "slots": db.DAILY_TIME_SLOTS,
        }
    if any(kw in lower_reply or kw in lower_user for kw in ("hotel", "room", "check-in", "check-out", "nights")):
        return {
            "type": "hotel_dates",
            "min_date": min_str,
            "max_date": max_str,
        }
    if any(kw in lower_reply or kw in lower_user for kw in ("flight", "airline", "cabin", "departure")):
        return {
            "type": "flight_datetime",
            "min_date": min_str,
            "max_date": max_str,
        }
    return None


@app.get("/api/health")
def health_check() -> dict[str, Any]:
    """Return runtime status and booking calendar configuration."""
    min_d, max_d = get_booking_date_bounds()
    return {
        "status": "ok",
        "model": get_model_name(),
        "mock_weather": os.getenv("USE_MOCK_WEATHER", "false").strip().lower() == "true",
        "min_date": min_d.isoformat(),
        "max_date": max_d.isoformat(),
        "time_slots": db.DAILY_TIME_SLOTS,
    }


@app.get("/api/sessions")
def list_sessions() -> dict[str, Any]:
    """List active chat sessions."""
    return {"sessions": sessions.list_summaries()}


@app.post("/api/sessions")
def create_session(payload: CreateSessionRequest | None = None) -> dict[str, Any]:
    """Create a fresh chat session."""
    title = payload.title.strip() if payload and payload.title.strip() else "New Chat"
    session = sessions.create(title=title)
    return {
        "id": session["id"],
        "title": session["title"],
        "created_at": session["created_at"],
        "messages": session["messages"],
    }


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    """Retrieve a session and its chat messages."""
    session = sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {
        "id": session["id"],
        "title": session["title"],
        "created_at": session["created_at"],
        "updated_at": session["updated_at"],
        "messages": session["messages"],
    }


@app.delete("/api/sessions/{session_id}")
def delete_session(session_id: str) -> dict[str, str]:
    """Delete a chat session."""
    if not sessions.delete(session_id):
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"status": "deleted"}


@app.get("/api/bookings")
def get_bookings() -> dict[str, Any]:
    """Return all saved hotel and hospital bookings plus supported catalog."""
    data = db.list_all_bookings()
    return {
        **data,
        "hospitals": db.HOSPITALS,
        "departments": db.DEPARTMENTS,
        "daily_time_slots": db.DAILY_TIME_SLOTS,
    }


@app.get("/api/slots")
def get_hospital_slots(hospital: str, department: str, date: str) -> dict[str, Any]:
    """Return available 1-hour appointment slots for a hospital, department, and date."""
    return check_appointment_slots(hospital=hospital, department=department, date=date)


@app.post("/api/chat")
def chat_endpoint(payload: ChatRequest) -> dict[str, Any]:
    """Handle a user chat message and return the assistant reply and tool metadata."""
    user_text = payload.message.strip()
    if not user_text:
        raise HTTPException(status_code=422, detail="Message cannot be empty.")

    session = sessions.get_or_create(payload.session_id)
    client = get_genai_client()

    reply_text, tool_events = run_chat_turn(
        session=session,
        user_message=user_text,
        client=client,
    )

    now = datetime.now(timezone.utc).isoformat()
    if not session["messages"] and session["title"] == "New Chat":
        session["title"] = _derive_session_title(user_text)

    ui_widget = derive_ui_widget(tool_events, reply_text, user_text)

    session["messages"].append(
        {
            "id": uuid.uuid4().hex[:10],
            "role": "user",
            "content": user_text,
            "tool_events": [],
            "timestamp": now,
        }
    )
    session["messages"].append(
        {
            "id": uuid.uuid4().hex[:10],
            "role": "assistant",
            "content": reply_text,
            "tool_events": tool_events,
            "ui_widget": ui_widget,
            "timestamp": now,
        }
    )
    session["updated_at"] = now

    return {
        "session_id": session["id"],
        "title": session["title"],
        "reply": reply_text,
        "tool_events": tool_events,
        "ui_widget": ui_widget,
        "bookings": db.list_all_bookings(),
    }

