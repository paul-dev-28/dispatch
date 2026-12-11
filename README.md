# Dispatch — Hands-Free Field Technician Voice Assistant

Dispatch is a full-duplex, hands-free AI voice assistant built for field technicians. It pairs real-time browser speech capture, streaming **Gemini** tool-calling, sentence-level **Edge-TTS** voice synthesis, and monotonic **generation-based interruption fencing** over a lightweight FastAPI WebSocket transport—running entirely on free-tier services with zero credit-card dependencies.

The core engineering focus is **safe barge-in and recovery during long-running field operations**—ensuring stale tool calls, queued audio, and obsolete LLM streams never leak into the active conversational turn.

---

## Architecture

```text
Field Technician (Browser)
       │
       │  WebSocket (/ws/voice) + Web Audio RMS VAD
       ▼
FastAPI Voice Server (agent/server.py)
       │
       ├── STT: Groq Whisper (whisper-large-v3-turbo) or Browser SpeechRecognition
       ├── Guard: Per-session monotonic TurnGuard (generation fencing)
       ├── LLM: Gemini (gemini-3.5-flash-lite) + Cancellable FieldBackend Tools
       └── TTS: Edge-TTS (en-US-AndrewNeural) sentence-streamed audio
```

### Generation-Based Interruption Flow

```text
Turn N: "Check the status of part 9911."
   └─▶ FieldBackend.lookup_part_status("9911") starts (4s simulated latency)

User speaks mid-lookup: "Actually, cancel that, tell me the weather at the site."
   ├─▶ Client RMS VAD aborts active <audio> playback & flushes audio queue
   ├─▶ TurnGuard.invalidate() bumps generation N → N+1 & cancels active asyncio.Task
   ├─▶ Stale tool, LLM, and TTS outputs fail guard.fence(N) and are discarded
   └─▶ Turn N+1 executes get_site_weather() and streams the spoken response
```

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Frontend** | React 18, Vite, Web Audio RMS VAD, `<audio>` playback queue |
| **Transport** | Native FastAPI WebSocket (`/ws/voice`) + REST telemetry endpoints |
| **STT** | Groq `whisper-large-v3-turbo` (free tier) with Browser Web Speech API fallback |
| **LLM & Tools** | Google Gemini (`gemini-3.5-flash-lite`) via `google-genai` SDK |
| **TTS** | `edge-tts` (`en-US-AndrewNeural`) sentence-streamed MP3 chunks |
| **Evaluation** | Python JSONL telemetry pipeline, latency analyzer, and deterministic stress harness |

---

## Field Operations Tools

| Tool | Behavior | Default Latency |
| :--- | :--- | :---: |
| `lookup_part_status(part_number)` | Simulates a slow inventory/ERP lookup to test mid-operation barge-in | `4.0 s` |
| `check_bay_status(bay)` | Checks service bay availability | `0.15 s` |
| `get_next_job()` | Fetches the technician's next scheduled inspection | `0.15 s` |
| `log_inspection(unit, result)` | Records pass/fail equipment inspection status | `0.15 s` |
| `get_site_weather()` | Retrieves live field-site temperature and weather conditions | `0.15 s` |

---

## Project Structure

```text
dispatch/
├── agent/
│   ├── server.py            # FastAPI WebSocket voice server, Groq STT & metrics API
│   ├── pipeline.py          # Gemini streaming tool loop & Edge-TTS synthesis
│   ├── interruption.py      # Per-session monotonic TurnGuard generation fence
│   ├── backend.py           # Cancellable async field-operations backend
│   ├── config.py            # Centralized environment configuration
│   ├── logging_utils.py     # Structured JSONL telemetry logger
│   └── requirements.txt
├── client/
│   ├── src/
│   │   ├── App.jsx
│   │   ├── hooks/
│   │   │   └── useVoiceSession.js   # WebSocket client, RMS VAD barge-in & audio queue
│   │   ├── components/
│   │   │   ├── VoicePanel.jsx       # Live transcript, state indicator & mic/text controls
│   │   │   ├── StatusBoard.jsx      # Per-turn STT/LLM/TTS latency & recovery board
│   │   │   └── ProviderBadge.jsx    # Active model, STT, voice & transport status
│   │   └── lib/
│   │       └── playbackMetrics.js   # Clock-synchronized browser playback telemetry
│   └── package.json
├── eval/
│   ├── fixtures/
│   │   ├── utterances.json
│   │   └── latency_utterances.json
│   ├── run_stress_test.py   # Deterministic 10-trial stale-generation fencing test
│   ├── analyze_stress.py    # Live interruption-to-playback-stop analyzer
│   ├── run_latency_test.py  # 20-utterance live run validator
│   └── analyze_latency.py   # Stage-by-stage p50/p95 latency summary
├── .env.example
└── README.md
```

---

## Quickstart

### 1. Backend Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r agent/requirements.txt
cp .env.example .env
```

Add your free Google AI Studio API key to `.env` (`GEMINI_API_KEY=...`). Optionally add `GROQ_API_KEY=...` for Whisper transcription (if omitted, the frontend automatically falls back to the browser's built-in SpeechRecognition API).

```bash
python agent/server.py
```

### 2. Frontend Setup

```bash
cd client
npm install
npm run dev
```

Open `http://localhost:5173`, allow microphone access (or use the text input bar), and test interrupting a slow lookup:
1. Say or send: `"Check the status of part 9911."`
2. Interrupt mid-lookup with: `"Actually, cancel that, tell me the weather at the site instead."`

---

## Evaluation & Telemetry

Run the deterministic interruption fencing stress test (10 trials):

```bash
python eval/run_stress_test.py --trials 10 --delay 0.5
```

Analyze live session telemetry recorded in `eval/results/events.jsonl`:

```bash
python eval/analyze_latency.py --events eval/results/events.jsonl --label live
python eval/analyze_stress.py --events eval/results/events.jsonl
```