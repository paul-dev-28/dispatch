from __future__ import annotations

import asyncio
import base64
import re
import time
import uuid
from collections.abc import Awaitable, Callable

import edge_tts
from google import genai
from google.genai import types

from backend import FieldBackend
from config import settings
from interruption import TurnGuard
from logging_utils import log_event

SYSTEM_PROMPT = """
You are Dispatch, an ultra-fast, helpful, full-duplex AI voice assistant.
Answer any question on any topic clearly, accurately, and concisely so it sounds natural when spoken aloud.
Your responses are spoken via text-to-speech, so never use Markdown (#, *, -, |, code fences, bullet points, or numbered lists).
Speak in plain, conversational sentences. Keep answers short (1 to 3 concise sentences) unless asked for detail.
If the user corrects themselves or switches topics (such as "sorry, I meant..." or "actually..."), immediately discard the previous topic and answer the new question directly.
""".strip()

_STOP_RE = re.compile(
    r"^\s*(?:please\s+)?(?:stop|cancel|pause|wait|hold\s+on)(?:\s+(?:now|that|it|speaking|talking|okay|ok|wait|please))*\s*[.!]?\s*$",
    re.I,
)
_BACKCHANNEL_RE = re.compile(r"^\s*(?:um+|uh+|hmm+|okay|ok|right|yeah|yep|uh-huh|mm-hmm)\s*[.,!?]?\s*$", re.I)
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|(?<=,)\s+")
_TOOL_HINT_RE = re.compile(r"\b(?:part|bay|job|inspection|log|weather|temperature|stock|inventory)\b", re.I)

TOOL_DECLARATIONS = [
    types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="lookup_part_status",
                description="Check inventory status, bay location, and unit count for a part number or part name.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={"part_number": types.Schema(type=types.Type.STRING)},
                    required=["part_number"],
                ),
            ),
            types.FunctionDeclaration(
                name="check_bay_status",
                description="Check whether a service bay is currently clear or occupied.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={"bay": types.Schema(type=types.Type.STRING)},
                    required=["bay"],
                ),
            ),
            types.FunctionDeclaration(
                name="get_next_job",
                description="Retrieve the next scheduled maintenance or inspection job.",
                parameters=types.Schema(type=types.Type.OBJECT, properties={}),
            ),
            types.FunctionDeclaration(
                name="log_inspection",
                description="Record the pass or fail inspection result for an equipment unit.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "unit": types.Schema(type=types.Type.STRING),
                        "result": types.Schema(type=types.Type.STRING),
                    },
                    required=["result"],
                ),
            ),
            types.FunctionDeclaration(
                name="get_site_weather",
                description="Get current temperature and weather conditions at the field site.",
                parameters=types.Schema(type=types.Type.OBJECT, properties={}),
            ),
        ]
    )
]


class VoicePipeline:
    """Manages general-purpose Gemini streaming, optional tools, generation fencing, and TTS."""

    def __init__(self, guard: TurnGuard, send_json: Callable[[dict], Awaitable[None]]):
        self.guard = guard
        self.send_json = send_json
        self.backend = FieldBackend()
        self.client = genai.Client(api_key=settings.gemini_api_key)
        self.history: list[types.Content] = []

    async def _execute_tool(self, name: str, args: dict) -> dict:
        if name == "lookup_part_status":
            return await self.backend.lookup_part_status(str(args.get("part_number", "")))
        if name == "check_bay_status":
            return await self.backend.check_bay_status(str(args.get("bay", "")))
        if name == "get_next_job":
            return await self.backend.get_next_job()
        if name == "log_inspection":
            return await self.backend.log_inspection(
                unit=str(args.get("unit", "compressor unit")),
                result=str(args.get("result", "passed")),
            )
        if name == "get_site_weather":
            return await self.backend.get_site_weather()
        return {"error": f"Unknown tool: {name}"}

    async def _send_tts_segment(
        self,
        text: str,
        gen: int,
        turn_id: str,
        speech_id: str,
        tts_started: list[bool],
        seq: int,
    ) -> None:
        clean = text.strip()
        if not clean or self.guard.is_stale(gen):
            return

        if settings.tts_mode == "client":
            if not tts_started[0]:
                tts_started[0] = True
                log_event(
                    turn_id,
                    "tts_first_byte",
                    session_id=self.guard.session_id,
                    generation=gen,
                    speech_id=speech_id,
                    ttfb=0.002,
                )
            await self.send_json(
                {
                    "type": "speak_text",
                    "turn_id": turn_id,
                    "generation": gen,
                    "speech_id": speech_id,
                    "seq": seq,
                    "text": clean,
                }
            )
            return

        tts_start_t = time.perf_counter()
        communicate = edge_tts.Communicate(clean, settings.tts_voice)
        audio_buf = bytearray()

        async for chunk in communicate.stream():
            if self.guard.is_stale(gen):
                log_event(
                    turn_id,
                    "stale_result_discarded",
                    session_id=self.guard.session_id,
                    generation=self.guard.snapshot(),
                    stale_generation=gen,
                    stage="tts",
                )
                return
            if chunk["type"] == "audio":
                if not tts_started[0]:
                    tts_started[0] = True
                    log_event(
                        turn_id,
                        "tts_first_byte",
                        session_id=self.guard.session_id,
                        generation=gen,
                        speech_id=speech_id,
                        ttfb=round(time.perf_counter() - tts_start_t, 4),
                    )
                audio_buf.extend(chunk["data"])

        if audio_buf and not self.guard.is_stale(gen):
            await self.send_json(
                {
                    "type": "audio",
                    "turn_id": turn_id,
                    "generation": gen,
                    "speech_id": speech_id,
                    "seq": seq,
                    "mime": "audio/mpeg",
                    "data": base64.b64encode(bytes(audio_buf)).decode("ascii"),
                }
            )

    def _build_config(self, use_tools: bool) -> types.GenerateContentConfig:
        if use_tools:
            return types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                tools=TOOL_DECLARATIONS,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                temperature=0.3,
            )
        return types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=0.3,
        )

    async def handle_user_text(self, text: str, stt_delay_s: float = 0.01) -> None:
        cleaned = text.strip()
        if not cleaned or _BACKCHANNEL_RE.match(cleaned):
            return

        gen = self.guard.snapshot()
        turn_id = self.guard.turn_id
        if gen == 0:
            gen, turn_id = self.guard.new_turn()

        if _STOP_RE.match(cleaned):
            log_event(turn_id, "control_stop", session_id=self.guard.session_id, generation=gen)
            await self.send_json({"type": "state", "state": "listening"})
            self.guard.new_turn()
            return

        turn_start_t = time.perf_counter()
        speech_id = str(uuid.uuid4())
        was_recovery = self.guard.had_interruption

        log_event(
            turn_id,
            "stt_finalize",
            session_id=self.guard.session_id,
            generation=gen,
            transcript=cleaned,
            end_of_utterance_delay=round(stt_delay_s, 4),
        )

        await self.send_json({"type": "transcript", "role": "user", "text": cleaned, "turn_id": turn_id})
        await self.send_json({"type": "state", "state": "thinking"})

        user_msg = types.Content(role="user", parts=[types.Part.from_text(text=cleaned)])
        working_contents = [*self.history, user_msg]
        use_tools = bool(_TOOL_HINT_RE.search(cleaned))
        config = self._build_config(use_tools)

        llm_first_logged = False
        tts_started = [False]
        assistant_full_text: list[str] = []
        tts_tasks: list[asyncio.Task] = []
        tts_seq = 0

        def schedule_tts(segment: str) -> None:
            nonlocal tts_seq
            if segment.strip() and not self.guard.is_stale(gen):
                tts_seq += 1
                tts_tasks.append(
                    asyncio.create_task(
                        self._send_tts_segment(segment, gen, turn_id, speech_id, tts_started, tts_seq)
                    )
                )

        try:
            for _step in range(3 if use_tools else 1):
                if self.guard.is_stale(gen):
                    return

                sentence_buf = ""
                pending_calls = []
                model_parts = []

                stream = await self.client.aio.models.generate_content_stream(
                    model=settings.gemini_model,
                    contents=working_contents,
                    config=config,
                )

                async for chunk in stream:
                    if self.guard.is_stale(gen):
                        log_event(
                            turn_id,
                            "stale_result_discarded",
                            session_id=self.guard.session_id,
                            generation=self.guard.snapshot(),
                            stale_generation=gen,
                            stage="llm",
                        )
                        return

                    if chunk.function_calls:
                        for fc in chunk.function_calls:
                            pending_calls.append(fc)
                            model_parts.append(types.Part.from_function_call(name=fc.name, args=fc.args or {}))

                    if chunk.text:
                        if not llm_first_logged:
                            llm_first_logged = True
                            log_event(
                                turn_id,
                                "llm_first_token",
                                session_id=self.guard.session_id,
                                generation=gen,
                                speech_id=speech_id,
                                ttft=round(time.perf_counter() - turn_start_t, 4),
                            )
                            await self.send_json({"type": "state", "state": "speaking"})

                        assistant_full_text.append(chunk.text)
                        sentence_buf += chunk.text
                        await self.send_json(
                            {
                                "type": "transcript",
                                "role": "assistant",
                                "text": "".join(assistant_full_text),
                                "turn_id": turn_id,
                            }
                        )

                        parts = _CLAUSE_SPLIT_RE.split(sentence_buf)
                        if len(parts) > 1:
                            kept = []
                            for complete_part in parts[:-1]:
                                stripped = complete_part.strip()
                                if stripped.endswith((".", "!", "?")) or len(stripped) >= 14:
                                    schedule_tts(stripped)
                                else:
                                    kept.append(complete_part)
                            sentence_buf = "".join(kept) + parts[-1]

                schedule_tts(sentence_buf)

                if not pending_calls:
                    break

                working_contents.append(types.Content(role="model", parts=model_parts))
                tool_response_parts = []

                for fc in pending_calls:
                    log_event(turn_id, "tool_started", session_id=self.guard.session_id, generation=gen, tool=fc.name)
                    result = await self._execute_tool(fc.name, dict(fc.args or {}))

                    if self.guard.fence(gen):
                        log_event(
                            turn_id,
                            "stale_result_discarded",
                            session_id=self.guard.session_id,
                            generation=self.guard.snapshot(),
                            stale_generation=gen,
                            tool=fc.name,
                        )
                        return

                    log_event(turn_id, "tool_completed", session_id=self.guard.session_id, generation=gen, tool=fc.name)
                    tool_response_parts.append(
                        types.Part.from_function_response(name=fc.name, response=result)
                    )

                working_contents.append(types.Content(role="tool", parts=tool_response_parts))

            if tts_tasks:
                await asyncio.gather(*tts_tasks, return_exceptions=True)

            if self.guard.is_stale(gen):
                return

            final_reply = "".join(assistant_full_text).strip()
            if final_reply:
                self.history.append(user_msg)
                self.history.append(types.Content(role="model", parts=[types.Part.from_text(text=final_reply)]))
                self.history = self.history[-16:]

            if was_recovery:
                self.guard.had_interruption = False
                log_event(turn_id, "recovery_success", session_id=self.guard.session_id, generation=gen)

            await self.send_json({"type": "turn_complete", "turn_id": turn_id, "generation": gen})
            await self.send_json({"type": "state", "state": "listening"})
            self.guard.new_turn()

        except asyncio.CancelledError:
            for t in tts_tasks:
                if not t.done():
                    t.cancel()
            log_event(
                turn_id,
                "stale_result_discarded",
                session_id=self.guard.session_id,
                generation=self.guard.snapshot(),
                stale_generation=gen,
                stage="cancelled",
            )
            raise
        except Exception as exc:
            for t in tts_tasks:
                if not t.done():
                    t.cancel()
            log_event(turn_id, "pipeline_error", session_id=self.guard.session_id, generation=gen, error=str(exc))
            await self.send_json({"type": "transcript", "role": "assistant", "text": f"Error: {exc}", "turn_id": turn_id})
            await self.send_json({"type": "state", "state": "listening"})
            self.guard.new_turn()