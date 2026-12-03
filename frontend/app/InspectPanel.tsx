import Inspector, { Selection, Turn } from "./Inspector";

type Props = {
  open: boolean;
  turns: Turn[] | null; // null = not loaded yet
  selected: Selection | null; // null = follow the newest call
  onSelect: (selection: Selection | null) => void;
  onClose: () => void;
};

// The Inspect panel sliding in from the right, over a backdrop that closes it when clicked.
export default function InspectPanel({ open, turns, selected, onSelect, onClose }: Props) {
  return (
    <>
      <div className={`inspect-backdrop ${open ? "open" : ""}`} onClick={onClose} />

      {/* Always rendered so it can slide out. */}
      <aside className={`inspect-panel ${open ? "open" : ""}`}>
        <div className="inspect-header">
          <h2>Inspect</h2>
          <button type="button" className="ghost" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>
        {!turns ? (
          <p>Loading...</p>
        ) : turns.length === 0 ? (
          <p>No messages yet.</p>
        ) : (
          <Inspector turns={turns} selected={selected} onSelect={onSelect} />
        )}
      </aside>
    </>
  );
}
