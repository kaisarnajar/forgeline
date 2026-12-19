import Inspector, { Selection, Turn } from "./Inspector";
import Panel from "./Panel";
import { ErrorNotice, Loading } from "./LoadState";

type Props = {
  open: boolean;
  turns: Turn[] | null; // null = not loaded yet
  error: string;
  onRetry: () => void;
  selected: Selection | null; // null = follow the newest call
  onSelect: (selection: Selection | null) => void;
  onClose: () => void;
};

export default function InspectPanel({ open, turns, error, onRetry, selected, onSelect, onClose }: Props) {
  return (
    <Panel open={open} title="Inspect" wide onClose={onClose}>
      <div className="inspect-body">
        {error ? (
          <ErrorNotice message={error} onRetry={onRetry} />
        ) : !turns ? (
          <Loading />
        ) : turns.length === 0 ? (
          <p className="inspect-about">
            Nothing to show yet. Send a message, and every model call it makes appears here: what was sent, what came back,
            and how many tokens it used.
          </p>
        ) : (
          <Inspector turns={turns} selected={selected} onSelect={onSelect} />
        )}
      </div>
    </Panel>
  );
}
