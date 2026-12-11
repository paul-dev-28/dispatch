const API_BASE = import.meta.env.VITE_TOKEN_SERVER_URL || "http://localhost:8000";

let serverOffsetMs = 0;

export async function syncServerClock() {
  const t0 = performance.now();
  const wall0 = Date.now();
  try {
    const res = await fetch(`${API_BASE}/clock`, { cache: "no-store" });
    const data = await res.json();
    const midpoint = wall0 + (performance.now() - t0) / 2;
    serverOffsetMs = data.server_epoch_ms - midpoint;
  } catch {
    serverOffsetMs = 0;
  }
}

export function serverEpochMs() {
  return Date.now() + serverOffsetMs;
}

export async function reportClientMetric(event, details = {}) {
  try {
    await fetch(`${API_BASE}/client-metrics`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        event,
        turn_id: details.turn_id,
        generation: details.generation,
        speech_id: details.speech_id,
        browser_epoch_ms: serverEpochMs(),
        browser_performance_ms: performance.now(),
        details,
      }),
      keepalive: true,
    });
  } catch {
    // Ignore telemetry network errors
  }
}