export default function ProviderBadge({ config }) {
  return (
    <div className="provider-badge">
      <span className={`dot ${config ? "" : "offline"}`} />
      <div>
        <strong>{config?.provider || "Connecting"}</strong>
        <span>
          {config
            ? ` · ${config.model} · ${config.stt} · ${config.speaker} · ${config.transport}`
            : " · Waiting for server"}
        </span>
      </div>
    </div>
  );
}