# Smart Booking Assistant (Chat Web UI + Free Gemini API)

An intelligent, context-aware conversational agent with a real ChatGPT-style **Web UI**, powered by **FastAPI**, **Google GenAI (`google-genai`)**, and the **free Gemini API**.

## Capabilities

1. **Context-Aware Hotel Booking**
   - Asks for missing details (**city**, **check-in date**, optional nights/guest name) across turns.
   - Checks the forecast temperature for the requested city and date via **Open-Meteo** (free, no API key required).
   - **Business Rule Enforcement:** Books a hotel **only if the temperature is strictly below 15°C** (`temp_c < 15.0`). If it is `15°C` or warmer, the booking is blocked and the assistant explains why.

2. **Hospital Appointment Booking**
   - Lists supported hospitals and departments.
   - Asks for missing details (**hospital**, **department**, **date**, **time slot**) naturally.
   - Checks real-time slot availability against SQLite (`bookings.db`) to prevent double-booking and confirms the appointment.

3. **Real Chat Web UI**
   - Clean responsive chat interface (`static/index.html`, `static/styles.css`, `static/app.js`) with light/dark theme support, conversation threads, starter prompts, inline tool status badges, and a live **My Bookings** sidebar.

---

## Project Structure

```text
.
├── app.py                       # FastAPI server + google-genai tool-calling chat loop
├── static/
│   ├── index.html               # Chat Web UI markup
│   ├── styles.css               # Responsive layout & light/dark theme
│   └── app.js                   # Chat state, session switching, live bookings UI
├── smart_booking_agent/
│   ├── db.py                    # SQLite persistence layer
│   └── tools.py                 # Weather (< 15°C rule), hotel, and appointment tools
├── tests/
│   ├── test_tools.py            # Tool & rule unit tests
│   └── test_app.py              # FastAPI endpoint & chat loop tests
├── .env.example                 # Environment template
└── requirements.txt             # Python dependencies
```

---

## Setup & Running

### 1. Get a Free Gemini API Key
1. Go to [Google AI Studio](https://aistudio.google.com/apikey) and sign in with your Google account (no credit card required).
2. Create an API key.

### 2. Configure `.env`
Copy `.env.example` into `.env` (or `smart_booking_agent/.env`) and add your key:

```bash
cp .env.example .env
```

Edit `.env`:
```env
GOOGLE_API_KEY=your-actual-free-gemini-api-key
AGENT_MODEL=gemini-3.5-flash-lite
USE_MOCK_WEATHER=false
```

### 3. Launch the Chat Web UI
```bash
.venv/bin/uvicorn app:app --reload
```
Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser.

### 4. Run Automated Tests
```bash
.venv/bin/pytest -v
```
