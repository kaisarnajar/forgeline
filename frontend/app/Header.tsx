import Icon, { IconName } from "./Icon";

export type PanelName = "inspect" | "memory" | "documents" | "feedback" | "settings";

type Props = {
  model: string; // "" = unknown, so the badge is hidden
  loading: boolean;
  openPanel: PanelName | null;
  onModelClick: () => void;
  onNewChat: () => void;
  onOpen: (panel: PanelName) => void;
};

const PANELS: { name: PanelName; label: string; icon: IconName }[] = [
  { name: "inspect", label: "Inspect", icon: "inspect" },
  { name: "memory", label: "Memory", icon: "memory" },
  { name: "documents", label: "Documents", icon: "documents" },
  { name: "feedback", label: "Feedback", icon: "feedback" },
  { name: "settings", label: "Settings", icon: "settings" },
];

export default function Header({ model, loading, openPanel, onModelClick, onNewChat, onOpen }: Props) {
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
          <Icon name="plus" size={15} />
          <span>New chat</span>
        </button>
        {PANELS.map((panel) => (
          <button
            key={panel.name}
            type="button"
            className={`ghost header-button${openPanel === panel.name ? " active" : ""}`}
            onClick={() => onOpen(panel.name)}
            aria-pressed={openPanel === panel.name}
            title={panel.label}
          >
            <Icon name={panel.icon} size={15} />
            <span>{panel.label}</span>
          </button>
        ))}
      </div>
    </header>
  );
}
