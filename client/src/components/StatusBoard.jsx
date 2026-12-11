import { useEffect, useMemo, useState } from "react";

const API_BASE = import.meta.env.VITE_TOKEN_SERVER_URL || "http://localhost:8000";

function ms(value) {
  return value == null ? "—" : `${(value * 1000).toFixed(0)} ms`;
}

export default function StatusBoard() {
  const [events, setEvents] = useState([]);

  useEffect(() => {
    const refresh = () =>
      fetch(`${API_BASE}/metrics/latest?n=120`, { cache: "no-store" })
        .then((r) => r.json())
        .then((d) => setEvents(d.events || []))
        .catch(() => {});
    refresh();
    const id = setInterval(refresh, 1000);
    return () => clearInterval(id);
  }, []);

  const latest = useMemo(() => {
    const ordered = [...events].reverse();
    const selectedTurn = ordered.find((e) =>
      ["client_playback_started", "tts_first_byte", "recovery_success", "stt_finalize"].includes(e.event)
    )?.turn_id;

    const turnEvents = selectedTurn ? events.filter((e) => e.turn_id === selectedTurn) : [];
    const find = (name) => [...turnEvents].reverse().find((e) => e.event === name);

    const stt = find("stt_finalize");
    const playback = find("client_playback_started");
    const endToEnd =
      playback?.timestamp != null && stt?.timestamp != null
        ? Math.max(0, (playback.timestamp - stt.timestamp) * 1000)
        : null;

    const isRecoveryTurn = Boolean(find("barge_in_detected") || find("recovery_success"));
    const turnStartTs = find("barge_in_detected")?.timestamp ?? stt?.timestamp ?? 0;
    const recentCycleEvents = isRecoveryTurn
      ? events.filter((e) => e.turn_id === selectedTurn || (e.timestamp >= turnStartTs - 10 && e.timestamp <= turnStartTs + 10))
      : [];

    return {
      turnId: selectedTurn,
      eou: stt?.end_of_utterance_delay,
      ttft: find("llm_first_token")?.ttft,
      ttfb: find("tts_first_byte")?.ttfb,
      endToEnd,
      interrupted: isRecoveryTurn,
      stopped: recentCycleEvents.some((e) => e.event === "client_playback_stopped"),
      stale: recentCycleEvents.some((e) => e.event === "stale_result_discarded"),
      recovered: Boolean(find("recovery_success")),
    };
  }, [events]);

  return (
    <section className="status-board">
      <div className="board-title">
        Latency{latest.turnId ? ` · turn ${latest.turnId.slice(0, 8)}` : ""}
      </div>
      <div className="metric-grid">
        <div><span>STT</span><strong>{ms(latest.eou)}</strong></div>
        <div><span>LLM</span><strong>{ms(latest.ttft)}</strong></div>
        <div><span>TTS</span><strong>{ms(latest.ttfb)}</strong></div>
        <div><span>Total</span><strong>{latest.endToEnd == null ? "—" : `${latest.endToEnd.toFixed(0)} ms`}</strong></div>
      </div>
      <div className="recovery-row">
        <span>Interruption <b>{latest.interrupted ? "✓" : "—"}</b></span>
        <span>Playback stopped <b>{latest.stopped ? "✓" : "—"}</b></span>
        <span>Stale result <b>{latest.stale ? "discarded" : "—"}</b></span>
        <span>Recovery <b>{latest.recovered ? "✓" : "—"}</b></span>
      </div>
    </section>
  );
}