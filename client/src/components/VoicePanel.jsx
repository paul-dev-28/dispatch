import { useEffect, useRef, useState } from "react";
import StatusBoard from "./StatusBoard.jsx";

const STATE_COPY = {
  connecting: { title: "Connecting", subtitle: "Opening voice socket" },
  listening: { title: "Listening", subtitle: "Ready to hear you" },
  thinking: { title: "Thinking", subtitle: "Generating response" },
  speaking: { title: "Speaking", subtitle: "Playing response (speak anytime to interrupt)" },
};

function MicIcon() {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 15a3.5 3.5 0 0 0 3.5-3.5V6a3.5 3.5 0 1 0-7 0v5.5A3.5 3.5 0 0 0 12 15Z" />
      <path d="M19 11.5a7 7 0 0 1-14 0" />
      <line x1="12" y1="18.5" x2="12" y2="22" />
      <line x1="8.5" y1="22" x2="15.5" y2="22" />
    </svg>
  );
}

function MicOffIcon() {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 15a3.5 3.5 0 0 0 3.5-3.5V6a3.5 3.5 0 0 0-6.8-1.1" />
      <path d="M8.5 8.5V11.5a3.5 3.5 0 0 0 5 3.17" />
      <path d="M19 11.5a7 7 0 0 1-9.8 6.4" />
      <path d="M5 11.5a7 7 0 0 0 1.3 4.06" />
      <line x1="12" y1="18.5" x2="12" y2="22" />
      <line x1="8.5" y1="22" x2="15.5" y2="22" />
      <line x1="3" y1="3" x2="21" y2="21" />
    </svg>
  );
}

export default function VoicePanel({ session }) {
  const { state, messages, muted, toggleMute, sendText } = session;
  const [draft, setDraft] = useState("");
  const scrollRef = useRef(null);

  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [messages]);

  const copy = STATE_COPY[state] || { title: state, subtitle: "" };

  const onSubmit = (e) => {
    e.preventDefault();
    if (!draft.trim()) return;
    sendText(draft);
    setDraft("");
  };

  return (
    <div className="chat-layout">
      <div className="chat-scroll" ref={scrollRef}>
        {messages.length === 0 ? (
          <div className="chat-empty">
            Ask anything—e.g. "What is the capital of India?"—and interrupt anytime with "Sorry, I meant USA."
          </div>
        ) : (
          messages.map((m) => (
            <div key={m.id} className={`message-row ${m.speaker === "You" ? "from-user" : "from-ai"}`}>
              <div className="message-bubble">{m.text}</div>
            </div>
          ))
        )}
      </div>

      <div className="voice-box">
        <div className="voice-box-main">
          <span className={`state-dot state-${state}`} />
          <div className="voice-box-text">
            <strong>{copy.title}</strong>
            <span>{copy.subtitle}</span>
          </div>
          <button
            type="button"
            className={`mic-button ${muted ? "is-muted" : "is-active"}`}
            onClick={toggleMute}
            title={muted ? "Unmute microphone" : "Mute microphone"}
            aria-label={muted ? "Unmute microphone" : "Mute microphone"}
          >
            {muted ? <MicOffIcon /> : <MicIcon />}
          </button>
        </div>

        <form onSubmit={onSubmit} style={{ display: "flex", gap: "8px" }}>
          <input
            type="text"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Or type a question / interruption..."
            style={{
              flex: 1,
              padding: "9px 12px",
              borderRadius: "10px",
              border: "1px solid var(--border)",
              background: "var(--bg)",
              color: "var(--text)",
            }}
          />
          <button
            type="submit"
            style={{
              padding: "9px 14px",
              borderRadius: "10px",
              border: "none",
              background: "var(--brown)",
              color: "#fff8ef",
              cursor: "pointer",
            }}
          >
            Send
          </button>
        </form>

        <StatusBoard />
      </div>
    </div>
  );
}