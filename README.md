<p align="center">
  <strong>Musa3ed (M3)</strong><br>
  <em>A portable AI Assistant — Hardware, Software, and Intelligence in One Device</em>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/python-3.11+-blue?logo=python&logoColor=white">
  <img alt="Flask" src="https://img.shields.io/badge/flask-REST%20API-lightgrey?logo=flask">
  <img alt="ESP32" src="https://img.shields.io/badge/ESP32-WROVER-orange?logo=espressif">
  <img alt="License" src="https://img.shields.io/badge/license-MIT-green">
  <img alt="Tests" src="https://img.shields.io/badge/tests-125%20passing-brightgreen">
</p>

---

## What is Musa3ed?

**Musa3ed** (Arabic: مساعد, "helper") is an open-source portable AI assistant built around the ESP32-WROVER microcontroller. It lets users interact with a multimodal AI through voice and camera — without needing a smartphone.

The project addresses a real problem: over-reliance on smartphones for everyday tasks. Musa3ed provides a dedicated, distraction-free device for voice queries, reminders, alarms, note-taking, contact lookup, and camera-based analysis — all through natural conversation.

The "M3" shorthand reflects the project's origin as a **Mawhiba MetaMinds (M3)** initiative.

### Key Features

- **Voice Assistant** — Speak naturally, get concise spoken answers. Powered by Google Gemini 2.5 Flash for understanding and Gemini TTS for synthesis.
- **Camera Vision** — Four modes: scene analysis, text reading (OCR), object identification, and description.
- **Persistent Memory** — Conversation history, user profile, and personal preferences survive across sessions.
- **Smart Actions** — Say "remind me to call the doctor" and Musa3ed parses intent and creates the reminder autonomously.
- **Apps** — Built-in Reminders, Alarms, Contacts, and Notes — all manageable by voice or through the web companion.
- **Companion Web App** — A browser-based interface for managing data, talking to Musa3ed from your laptop, configuring the device over USB, and mirroring the OLED display live.
- **Security** — API key device authentication, session-based dashboard login, per-IP rate limiting, input sanitization, prompt injection defence, and security headers on every response.

---

## Architecture

```
       ESP32-WROVER (Firmware)                     Python Backend (Docker/Host)
=====================================        ======================================
Core 1: Audio + OLED UI + Buttons    ──WiFi──>  Flask REST API
Core 0: Screen Mirror + Polling      <──WiFi──  SQLite DB + Gemini AI

[Hardware]                                    [Processing]
MAX9814 Mic ──(WAV)──> POST /ask     ──>      Gemini 2.5 Flash → TTS →
OV3660 Cam  ──(JPG)──> POST /see     ──>      ← Binary Resp: [4B len][text][8-bit PCM]
SSD1306 OLED <── Live Mirror ──>     <──>     Web Dashboard / Companion App
Buttons × 3  ── Remote Control ──>
```

The system uses a custom binary protocol over HTTP for low-overhead communication with the ESP32, while the web companion app uses standard JSON endpoints with base64-encoded audio.

---

## Quick Start

### 1. Backend

```bash
git clone https://github.com/your-username/M3.git
cd M3
cp .env.example .env        # Edit with your GEMINI_API_KEY
docker-compose up -d --build
```

The dashboard is live at `http://localhost:5000/dashboard`.

**Without Docker:**
```bash
cd backend
pip install -r requirements.txt
python server.py
```

### 2. Firmware

1. Open `firmware/firmware.ino` in Arduino IDE (select **ESP32 WROVER** board).
2. Flash to your device.
3. On first boot, the device creates a WiFi access point named **M3-Setup**.
4. Connect to it and navigate to `http://192.168.4.1` to enter your WiFi credentials and backend IP.

### 3. Companion App

The companion app is served directly from the backend at `http://localhost:5000/app`. Open it in Chrome/Edge (89+), enter your credentials on the Device page, and connect. The app supports voice input, data management, and USB serial configuration of the ESP32.

Alternatively, open `frontend/index.html` directly (enter the backend URL manually on the Device page).

---

## Project Structure

```
M3/
├── .env.example             # Environment variable template
├── .github/workflows/ci.yml # CI pipeline (lint + test)
├── backend/
│   ├── server.py            # Flask routes and request handling
│   ├── database.py          # SQLite schema, CRUD, migration
│   ├── ai.py                # Gemini chat + vision + TTS
│   ├── actions.py           # Intent parser (ACTION:ADD_REMINDER etc.)
│   ├── memory.py            # Context builder (system prompt)
│   ├── auth.py              # Auth, rate limiting, input sanitization
│   ├── audio_utils.py       # PCM conversion, binary protocol
│   ├── screen.py            # OLED framebuffer → PNG renderer
│   ├── state.py             # Shared mutable state
│   ├── pc_mic.py            # Optional host-PC microphone support
│   ├── config.py            # Configuration loader
│   ├── requirements.txt     # Python dependencies
│   ├── templates/
│   │   └── dashboard.html   # Admin dashboard (OLED mirror + controls)
│   └── tests/               # 125 passing pytest test cases
│       ├── conftest.py
│       ├── test_database.py
│       ├── test_actions.py
│       ├── test_auth.py
│       ├── test_routes.py
│       ├── test_memory.py
│       └── test_audio_utils.py
├── firmware/
│   ├── firmware.ino          # FreeRTOS C++ source (dual-core)
│   ├── config.h              # Pin definitions (gitignored)
│   └── config.h.example      # Template for hardware config
├── frontend/
│   ├── index.html            # Companion app SPA
│   ├── app.js                # App logic (voice, serial, CRUD)
│   └── style.css             # Dark-themed responsive UI
├── docs/
│   ├── API.md                # REST API reference
│   └── DEPLOYMENT.md         # Deployment guide (Docker, VPS, Pi)
├── docker-compose.yml
├── Dockerfile
└── LICENSE
```

---

## API Highlights

| Endpoint | Method | Auth | Description |
|---|---|---|---|
| `/ask-esp32-audio` | POST | API Key | Process WAV audio, return binary response |
| `/ask-web-audio` | POST | Session/Bearer | Process WAV from web, return JSON + base64 audio |
| `/see?mode=X` | POST | API Key | Analyze JPEG image (analyze/describe/read/identify) |
| `/api/login` | POST | — | JSON login, returns Bearer token |
| `/api/register` | POST | — | JSON registration |
| `/reminders` | GET/POST/DELETE | Session/Bearer/Key | Manage reminders |
| `/alarms` | GET/POST/DELETE | Session/Bearer/Key | Manage alarms |
| `/contacts` | GET/POST/DELETE | Session/Bearer/Key | Manage contacts |
| `/notes` | GET/POST/PUT/DELETE | Session/Bearer/Key | Manage notes |
| `/profile` | GET/POST | Session/Bearer/Key | User profile and preferences |
| `/devices` | GET/POST | Session/Bearer | Register and list ESP32 devices |
| `/me` | GET | Session/Bearer | Current user info |
| `/app` | GET | — | Companion web app |
| `/pending` | GET | API Key | Poll for remote commands |
| `/screen-update` | POST | API Key | Upload OLED framebuffer |
| `/screen` | GET | — | Get OLED mirror as PNG |

See [docs/API.md](docs/API.md) for the full specification including the custom binary protocol.

### Web search and future work

- **Web search (grounding):** Set `M3_GROUNDING=1` in your environment to enable Gemini Grounding with Google Search for voice queries. The model can then use real-time web results for questions about weather, news, or current events. This uses a separate paid quota (~$35/1k grounded queries).
- **Browser agent:** Full browse/click/fill automation (e.g. via Playwright or an MCP server) is planned for future work. Today, grounding provides search-backed answers without a full browser.

---

## Hardware

| Component | Role | GPIO |
|---|---|---|
| ESP32-WROVER | Main MCU (dual-core, PSRAM) | — |
| MAX9814 | Microphone (AGC, ADC input) | GPIO33 |
| OV3660 | Camera (VGA JPEG) | Multiple |
| SSD1306 | 128×64 OLED display (I2C) | GPIO13/14 |
| HW-104 | Audio amplifier (PWM to speaker) | GPIO2 |
| 3× Buttons | Navigation (Select, Left, Right) | GPIO15, 32, 33 |

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for wiring details and the hardware schematic.

---

## Security

Security was a first-class design concern throughout the project:

- **Device authentication** — Every ESP32 request requires a valid `X-API-Key` header matched against the device registry.
- **Multi-user system** — Database-backed user accounts with password hashing (PBKDF2 via Werkzeug).
- **Triple auth support** — Session cookies (dashboard), Bearer tokens (companion SPA), and API keys (ESP32) — all unified through a single auth decorator.
- **Session-based login** — The web dashboard and companion app use `httponly` session cookies with 7-day TTL.
- **Rate limiting** — Per-IP sliding-window rate limiter (60 req/min) on all AI endpoints.
- **Input sanitization** — All user text is stripped of control characters and truncated to safe lengths.
- **Prompt injection defence** — `ACTION:` lines in user-provided text are stripped before reaching the AI context.
- **Security headers** — Every response includes CSP, X-Frame-Options, X-Content-Type-Options, Referrer-Policy, and Permissions-Policy.
- **No secrets in code** — All credentials loaded from environment variables; `config.h` and `.env` are gitignored.

---

## Testing

```bash
cd backend
pip install pytest
python -m pytest tests/ -v
```

The test suite covers 125 cases across the database layer, action parser, authentication, multi-user registration, input validation, memory system, audio utilities, and all HTTP routes.

---

## Deployment Options

| Method | Best For |
|---|---|
| Docker Compose | Production, any Linux server |
| Bare metal | Development, Raspberry Pi |
| systemd service | Always-on Linux VPS |
| GitHub Pages | Frontend companion app (free hosting) |

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for step-by-step instructions including HTTPS with Nginx.

---

## Acknowledgments

AI tools were used as development accelerators during the project — primarily for API exploration, boilerplate generation, and documentation drafting. All architectural decisions, security implementations, and integration work were designed and validated by the team. The use of AI assistance reflects modern software engineering practice and is disclosed here in the spirit of academic transparency.

---

## License

MIT — see [LICENSE](LICENSE).
