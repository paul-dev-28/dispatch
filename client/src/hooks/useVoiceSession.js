import { useCallback, useEffect, useRef, useState } from "react";
import { reportClientMetric, syncServerClock } from "../lib/playbackMetrics.js";

const API_BASE = import.meta.env.VITE_TOKEN_SERVER_URL || "http://localhost:8000";
const WS_URL = API_BASE.replace(/^http/, "ws") + "/ws/voice";

export function useVoiceSession() {
  const [state, setState] = useState("connecting");
  const [messages, setMessages] = useState([]);
  const [muted, setMuted] = useState(false);
  const [provider, setProvider] = useState(null);

  const wsRef = useRef(null);
  const stateRef = useRef("connecting");
  const mutedRef = useRef(false);
  const audioQueueRef = useRef([]);
  const currentAudioRef = useRef(null);
  const activeTurnRef = useRef(null);
  const playbackStartedTurnRef = useRef(null);

  stateRef.current = state;
  mutedRef.current = muted;

  const stopPlayback = useCallback((reason = "client_playback_stopped") => {
    audioQueueRef.current = [];
    const audio = currentAudioRef.current;
    if (audio) {
      audio.onended = null;
      audio.pause();
      if (audio.src) URL.revokeObjectURL(audio.src);
      currentAudioRef.current = null;
      if (activeTurnRef.current) {
        reportClientMetric(reason, activeTurnRef.current);
      }
    }
  }, []);

  const playNext = useCallback(() => {
    if (currentAudioRef.current || audioQueueRef.current.length === 0) return;

    const item = audioQueueRef.current.shift();
    activeTurnRef.current = {
      turn_id: item.turn_id,
      generation: item.generation,
      speech_id: item.speech_id,
    };

    const bytes = Uint8Array.from(atob(item.data), (c) => c.charCodeAt(0));
    const url = URL.createObjectURL(new Blob([bytes], { type: item.mime || "audio/mpeg" }));
    const audio = new Audio(url);
    currentAudioRef.current = audio;

    audio.onplaying = () => {
      if (playbackStartedTurnRef.current !== item.turn_id) {
        playbackStartedTurnRef.current = item.turn_id;
        reportClientMetric("client_playback_started", activeTurnRef.current);
      }
    };

    audio.onended = () => {
      URL.revokeObjectURL(url);
      currentAudioRef.current = null;
      if (audioQueueRef.current.length === 0 && activeTurnRef.current) {
        reportClientMetric("client_playback_ended", activeTurnRef.current);
      }
      playNext();
    };

    audio.play().catch(() => {
      currentAudioRef.current = null;
      playNext();
    });
  }, []);

  const sendText = useCallback(
    (text) => {
      const clean = text.trim();
      if (!clean || wsRef.current?.readyState !== WebSocket.OPEN) return;
      if (stateRef.current === "speaking" || stateRef.current === "thinking") {
        stopPlayback();
        wsRef.current.send(JSON.stringify({ type: "barge_in" }));
      }
      wsRef.current.send(JSON.stringify({ type: "transcript", text: clean }));
    },
    [stopPlayback]
  );

  useEffect(() => {
    syncServerClock();
    const clockTimer = setInterval(syncServerClock, 30000);

    const ws = new WebSocket(WS_URL);
    wsRef.current = ws;

    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === "ready") {
        setProvider(msg.provider);
      } else if (msg.type === "state") {
        setState(msg.state);
      } else if (msg.type === "interrupt_ack") {
        stopPlayback();
      } else if (msg.type === "transcript") {
        setMessages((prev) => {
          const id = `${msg.role}-${msg.turn_id}`;
          const next = { id, speaker: msg.role === "user" ? "You" : "AI", text: msg.text };
          const idx = prev.findIndex((m) => m.id === id);
          if (idx === -1) return [...prev, next];
          const copy = [...prev];
          copy[idx] = next;
          return copy;
        });
      } else if (msg.type === "audio") {
        audioQueueRef.current.push(msg);
        playNext();
      }
    };

    ws.onclose = () => setState("connecting");

    return () => {
      clearInterval(clockTimer);
      stopPlayback();
      ws.close();
    };
  }, [playNext, stopPlayback]);

  // Microphone VAD + Barge-in + STT capture
  useEffect(() => {
    if (!provider) return;
    let cancelled = false;
    let stream = null;
    let audioCtx = null;
    let rafId = null;
    let recognition = null;
    let recorder = null;
    let chunks = [];

    async function initMic() {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        if (cancelled) return;

        audioCtx = new AudioContext();
        const source = audioCtx.createMediaStreamSource(stream);
        const analyser = audioCtx.createAnalyser();
        analyser.fftSize = 512;
        source.connect(analyser);
        const data = new Uint8Array(analyser.frequencyBinCount);

        let loudFrames = 0;
        let lastVoiceTs = 0;
        let recording = false;

        const useGroq = provider.stt === "Groq Whisper";

        if (!useGroq) {
          const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
          if (SR) {
            recognition = new SR();
            recognition.continuous = true;
            recognition.interimResults = true;
            recognition.lang = "en-US";
            recognition.onresult = (e) => {
              if (mutedRef.current) return;
              for (let i = e.resultIndex; i < e.results.length; i++) {
                if (e.results[i].isFinal) {
                  const text = e.results[i][0].transcript.trim();
                  if (text && wsRef.current?.readyState === WebSocket.OPEN) {
                    wsRef.current.send(JSON.stringify({ type: "transcript", text }));
                  }
                }
              }
            };
            recognition.onend = () => {
              if (!cancelled) {
                try { recognition.start(); } catch {}
              }
            };
            recognition.start();
          }
        }

        const monitor = () => {
          if (cancelled) return;
          analyser.getByteTimeDomainData(data);
          let sum = 0;
          for (let i = 0; i < data.length; i++) {
            const v = (data[i] - 128) / 128;
            sum += v * v;
          }
          const rms = Math.sqrt(sum / data.length);
          const now = performance.now();

          if (!mutedRef.current && rms > 0.08) {
            loudFrames++;
            lastVoiceTs = now;

            // Instant barge-in after ~3 frames (~50ms) of speech while assistant is active
            if (loudFrames === 5 && (stateRef.current === "speaking" || stateRef.current === "thinking")) {
              stopPlayback();
              if (wsRef.current?.readyState === WebSocket.OPEN) {
                wsRef.current.send(JSON.stringify({ type: "barge_in" }));
              }
            }

            if (useGroq && !recording && loudFrames >= 2) {
              chunks = [];
              recorder = new MediaRecorder(stream, { mimeType: "audio/webm" });
              recorder.ondataavailable = (e) => e.data.size > 0 && chunks.push(e.data);
              recorder.onstop = async () => {
                const blob = new Blob(chunks, { type: "audio/webm" });
                if (blob.size < 1000 || wsRef.current?.readyState !== WebSocket.OPEN) return;
                const buf = await blob.arrayBuffer();
                const b64 = btoa(String.fromCharCode(...new Uint8Array(buf)));
                wsRef.current.send(JSON.stringify({ type: "audio", mime: "audio/webm", data: b64 }));
              };
              recorder.start();
              recording = true;
            }
          } else {
            loudFrames = 0;
            if (useGroq && recording && now - lastVoiceTs > 650) {
              recording = false;
              recorder?.stop();
            }
          }

          rafId = requestAnimationFrame(monitor);
        };

        rafId = requestAnimationFrame(monitor);
      } catch {
        // Mic permission denied; text input fallback remains usable
      }
    }

    initMic();
    return () => {
      cancelled = true;
      if (rafId) cancelAnimationFrame(rafId);
      try { recognition?.stop(); } catch {}
      if (recorder?.state === "recording") recorder.stop();
      audioCtx?.close();
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, [provider, stopPlayback]);

  return {
    state,
    messages,
    muted,
    provider,
    toggleMute: () => setMuted((m) => !m),
    sendText,
  };
}