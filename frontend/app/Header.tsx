type Props = {
  model: string; // "" = unknown, so the badge is hidden
  loading: boolean;
  onModelClick: () => void;
  onNewChat: () => void;
  onInspect: () => void;
  onMemory: () => void;
  onDocuments: () => void;
  onSettings: () => void;
};

export default function Header({ model, loading, onModelClick, onNewChat, onInspect, onMemory, onDocuments, onSettings }: Props) {
  return (
    <header>
      <div className="brand">
        <span className="brand-mark" aria-hidden="true">
          F
        </span>
        <span className="brand-name">Forgeline</span>
        {model && (
          <button type="button" className="model-badge" onClick={onModelClick} disabled={loading} title="Change model (/model)">
            {model}
          </button>
        )}
      </div>
      <div className="header-buttons">
        {/* Only on narrow screens, where the sidebar (with its own New chat) is hidden. */}
        <button type="button" className="ghost header-new-chat" onClick={onNewChat} disabled={loading}>
          New chat
        </button>
        <button type="button" className="ghost" onClick={onInspect}>
          Inspect
        </button>
        <button type="button" className="ghost" onClick={onMemory}>
          Memory
        </button>
        <button type="button" className="ghost" onClick={onDocuments}>
          Documents
        </button>
        <button type="button" className="ghost" onClick={onSettings}>
          Settings
        </button>
      </div>
    </header>
  );
}
