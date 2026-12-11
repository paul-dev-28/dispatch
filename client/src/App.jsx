import ProviderBadge from "./components/ProviderBadge.jsx";
import VoicePanel from "./components/VoicePanel.jsx";
import { useVoiceSession } from "./hooks/useVoiceSession.js";

export default function App() {
  const session = useVoiceSession();

  return (
    <div className="app-shell">
      <header className="app-header">
        <ProviderBadge config={session.provider} />
      </header>
      <VoicePanel session={session} />
    </div>
  );
}