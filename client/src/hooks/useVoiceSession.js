import { useCallback, useEffect, useRef, useState } from "react";
import { reportClientMetric, syncServerClock } from "../lib/playbackMetrics.js";

const API_BASE = (import.meta.env.VITE_TOKEN_SERVER_URL || "http://localhost:8000").replace(/\/+$/, "");
const WS_URL = API_BASE.replace(/^http/, "ws") + "/ws/voice";

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}

export function useVoiceSession() {
  const [state, setState] = useState("connecting");
  const [messages, setMessages] = useState([]);
  const [muted, setMuted] = useState(false);
  const [provider, setProvider] = useState(null);

  const wsRef = useRef(null);
  const stateRef = useRef("connecting");
  const mutedRef = useRef(false);
  const streamRef = useRef(null);
  const recognitionRef = useRef(null);
  const audioQueueRef = useRef([]);
  const currentAudioRef = useRef(null);
  const speakingSpeechRef = useRef(false);
  const lastSpokenEndRef = useRef(0);
  const userBargeInRef = useRef(false);
  const activeTurnRef = useRef(null);
  const playbackStartedTurnRef = useRef(null);
  const activeGenRef = useRef(0);

  stateRef.current = state;
  mutedRef.current = muted;

  const stopPlayback = useCallback((reason = "client_playback_stopped") => {
    audioQueueRef.current = [];
    let stopped = false;

    if (
      "speechSynthesis" in window &&
      (window.speechSynthesis.speaking || window.speechSynthesis.pending || speakingSpeechRef.current)
    ) {
      window.speechSynthesis.cancel();
      speakingSpeechRef.current = false;
      lastSpokenEndRef.current = performance.now();
      stopped = true;
    }

    const audio = currentAudioRef.current;
    if (audio) {
      audio.onended = null;
      audio.pause();
      if (audio.src) URL.revokeObjectURL(audio.src);
      currentAudioRef.current = null;
      lastSpokenEndRef.current = performance.now();
      stopped = true;
    }

    if (stopped && activeTurnRef.current) {
      reportClientMetric(reason, activeTurnRef.current);
    }
  }, []);

  const playNext = useCallback(() => {
    if (currentAudioRef.current || speakingSpeechRef.current || audioQueueRef.current.length === 0) return;

    const item = audioQueueRef.current.shift();
    if (item.generation && item.generation < activeGenRef.current) {
      playNext();
      return;
    }

    activeTurnRef.current = {
      turn_id: item.turn_id,
      generation: item.generation,
      speech_id: item.speech_id,
    };

    if (item.kind === "text") {
      if (!("speechSynthesis" in window)) {
        playNext();
        return;
      }
      const utter = new SpeechSynthesisUtterance(item.text);
      utter.rate = 1.08;
      speakingSpeechRef.current = true;

      utter.onstart = () => {
        if (playbackStartedTurnRef.current !== item.turn_id) {
          playbackStartedTurnRef.current = item.turn_id;
          reportClientMetric("client_playback_started", activeTurnRef.current);
        }
      };

      utter.onend = () => {
        speakingSpeechRef.current = false;
        lastSpokenEndRef.current = performance.now();
        if (audioQueueRef.current.length === 0 && activeTurnRef.current) {
          reportClientMetric("client_playback_ended", activeTurnRef.current);
        }
        playNext();
      };

      utter.onerror = () => {
        speakingSpeechRef.current = false;
        lastSpokenEndRef.current = performance.now();
        playNext();
      };

      window.speechSynthesis.speak(utter);
      return;
    }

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
      lastSpokenEndRef.current = performance.now();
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

  const triggerBargeIn = useCallback(() => {
    userBargeInRef.current = true;
    activeGenRef.current += 1;
    stopPlayback();
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "barge_in" }));
    }
  }, [stopPlayback]);

  const sendText = useCallback(
    (text) => {
      const clean = text.trim();
      if (!clean || wsRef.current?.readyState !== WebSocket.OPEN) return;
      if (stateRef.current === "speaking" || stateRef.current === "thinking" || speakingSpeechRef.current) {
        triggerBargeIn();
      }
      userBargeInRef.current = false;
      wsRef.current.send(JSON.stringify({ type: "transcript", text: clean }));
    },
    [triggerBargeIn]
  );

  const toggleMute = useCallback(() => {
    setMuted((prev) => {
      const next = !prev;
      mutedRef.current = next;

      if (streamRef.current) {
        streamRef.current.getAudioTracks().forEach((track) => {
          track.enabled = !next;
        });
      }

      if (next) {
        try {
          recognitionRef.current?.stop();
        } catch {}
      } else {
        userBargeInRef.current = false;
        lastSpokenEndRef.current = 0;
        try {
          recognitionRef.current?.start();
        } catch {}
      }

      return next;
    });
  }, []);

  useEffect(() => {
    let closed = false;
    let reconnectTimer = null;
    let backoffMs = 400;

    syncServerClock();
    const clockTimer = setInterval(syncServerClock, 30000);

    const connect = () => {
      if (closed) return;
      fetch(`${API_BASE}/health`).catch(() => {});

      const ws = new WebSocket(WS_URL);
      wsRef.current = ws;

      ws.onopen = () => {
        backoffMs = 400;
      };

      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "ready") {
          setProvider(msg.provider);
        } else if (msg.type === "state") {
          setState(msg.state);
          if (msg.state === "listening" && !window.speechSynthesis?.speaking) {
            speakingSpeechRef.current = false;
          }
        } else if (msg.type === "interrupt_ack") {
          activeGenRef.current = Math.max(activeGenRef.current, msg.generation || 0);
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
        } else if (msg.type === "speak_text") {
          activeGenRef.current = Math.max(activeGenRef.current, msg.generation || 0);
          audioQueueRef.current.push({ ...msg, kind: "text" });
          playNext();
        } else if (msg.type === "audio") {
          activeGenRef.current = Math.max(activeGenRef.current, msg.generation || 0);
          audioQueueRef.current.push({ ...msg, kind: "audio" });
          playNext();
        }
      };

      ws.onclose = () => {
        if (closed) return;
        setState("connecting");
        reconnectTimer = setTimeout(connect, backoffMs);
        backoffMs = Math.min(backoffMs * 2, 5000);
      };
    };

    connect();

    return () => {
      closed = true;
      clearInterval(clockTimer);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      stopPlayback();
      wsRef.current?.close();
    };
  }, [playNext, stopPlayback]);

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
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
        if (cancelled) return;
        streamRef.current = stream;
        stream.getAudioTracks().forEach((track) => {
          track.enabled = !mutedRef.current;
        });

        audioCtx = new AudioContext();
        const source = audioCtx.createMediaStreamSource(stream);
        const analyser = audioCtx.createAnalyser();
        analyser.fftSize = 256;
        source.connect(analyser);
        const data = new Uint8Array(analyser.frequencyBinCount);

        let loudFrames = 0;
        let lastVoiceTs = 0;
        let recording = false;

        const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
        const useBrowserSR = Boolean(SR);
        const useGroqFallback = !useBrowserSR && Boolean(provider.stt);

        if (useBrowserSR) {
          recognition = new SR();
          recognitionRef.current = recognition;
          recognition.continuous = true;
          recognition.interimResults = true;
          recognition.lang = "en-US";

          recognition.onresult = (e) => {
            if (mutedRef.current) return;

            const synthActive =
              "speechSynthesis" in window ? window.speechSynthesis.speaking : speakingSpeechRef.current;
            const isPlayingAudio = (speakingSpeechRef.current && synthActive) || Boolean(currentAudioRef.current);
            const inNaturalTailCooldown =
              !userBargeInRef.current && performance.now() - lastSpokenEndRef.current < 180;

            if (isPlayingAudio || inNaturalTailCooldown) return;

            for (let i = e.resultIndex; i < e.results.length; i++) {
              const transcript = e.results[i][0].transcript.trim();
              if (!transcript) continue;

              if (stateRef.current === "thinking") {
                triggerBargeIn();
              }

              if (e.results[i].isFinal && wsRef.current?.readyState === WebSocket.OPEN) {
                userBargeInRef.current = false;
                wsRef.current.send(JSON.stringify({ type: "transcript", text: transcript }));
              }
            }
          };

          recognition.onend = () => {
            if (!cancelled && !mutedRef.current) {
              try {
                recognition.start();
              } catch {}
            }
          };

          if (!mutedRef.current) {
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
          const isAssistantActive =
            stateRef.current === "speaking" ||
            stateRef.current === "thinking" ||
            speakingSpeechRef.current ||
            Boolean(currentAudioRef.current);

          const threshold = isAssistantActive ? 0.105 : 0.065;

          if (!mutedRef.current && rms > threshold) {
            loudFrames++;
            lastVoiceTs = now;

            if (loudFrames === 4 && isAssistantActive) {
              triggerBargeIn();
            }

            if (useGroqFallback && !recording && loudFrames >= 2) {
              chunks = [];
              recorder = new MediaRecorder(stream, { mimeType: "audio/webm" });
              recorder.ondataavailable = (e) => e.data.size > 0 && chunks.push(e.data);
              recorder.onstop = async () => {
                const blob = new Blob(chunks, { type: "audio/webm" });
                if (blob.size < 800 || wsRef.current?.readyState !== WebSocket.OPEN) return;
                const b64 = arrayBufferToBase64(await blob.arrayBuffer());
                wsRef.current.send(JSON.stringify({ type: "audio", mime: "audio/webm", data: b64 }));
              };
              recorder.start();
              recording = true;
            }
          } else {
            loudFrames = 0;
            if (useGroqFallback && recording && now - lastVoiceTs > 280) {
              recording = false;
              recorder?.stop();
            }
          }

          rafId = requestAnimationFrame(monitor);
        };

        rafId = requestAnimationFrame(monitor);
      } catch {}
    }

    initMic();
    return () => {
      cancelled = true;
      recognitionRef.current = null;
      streamRef.current = null;
      if (rafId) cancelAnimationFrame(rafId);
      try {
        recognition?.stop();
      } catch {}
      if (recorder?.state === "recording") recorder.stop();
      audioCtx?.close();
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, [provider, triggerBargeIn]);

  return {
    state,
    messages,
    muted,
    provider,
    toggleMute,
    sendText,
  };
}