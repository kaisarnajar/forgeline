import Inspector, { Selection, Turn } from "./Inspector";
import Panel from "./Panel";

type Props = {
  open: boolean;
  turns: Turn[] | null; // null = not loaded yet
  error: string;
  selected: Selection | null; // null = follow the newest call
  onSelect: (selection: Selection | null) => void;
  onClose: () => void;
};

export default function InspectPanel({ open, turns, error, selected, onSelect, onClose }: Props) {
  return (
    <Panel open={open} title="Inspect" wide onClose={onClose}>
      <div className="inspect-body">
        {error ? (
          <p className="settings-error">{error}</p>
        ) : !turns ? (
          <p>Loading...</p>
        ) : turns.length === 0 ? (
          <p>No messages yet.</p>
        ) : (
          <Inspector turns={turns} selected={selected} onSelect={onSelect} />
        )}
      </div>
    </Panel>
  );
}
