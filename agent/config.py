from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str = "") -> str:
    val = os.getenv(name)
    return val.strip() if val and val.strip() else default


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = _env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY")
    groq_api_key: str = _env("GROQ_API_KEY")
    gemini_model: str = _env("GEMINI_MODEL", "gemini-3.5-flash-lite")
    tts_voice: str = _env("TTS_VOICE", "en-US-AndrewNeural")
    slow_tool_delay_s: float = float(_env("SIMULATED_TOOL_DELAY_S", "4.0"))
    fast_tool_delay_s: float = float(_env("FAST_TOOL_DELAY_S", "0.15"))
    server_port: int = int(_env("SERVER_PORT", "8000"))
    client_origins: str = _env("CLIENT_ORIGINS", "http://localhost:5173")

    @property
    def allowed_origins(self) -> list[str]:
        return [o.strip() for o in self.client_origins.split(",") if o.strip()]

    @property
    def stt_provider(self) -> str:
        return "Groq Whisper" if self.groq_api_key else "Browser Speech"

    def validate(self) -> None:
        if not self.gemini_api_key:
            raise RuntimeError("Missing GEMINI_API_KEY (or GOOGLE_API_KEY) in environment.")

    def public_info(self) -> dict:
        return {
            "provider": "Gemini + Edge-TTS",
            "model": self.gemini_model,
            "speaker": self.tts_voice,
            "stt": self.stt_provider,
            "transport": "WebSocket",
        }


settings = Settings()