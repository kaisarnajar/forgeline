import { useDismiss } from "./hooks";
import { CitationSource } from "./types";

export default function CitationPanel({ source, onClose }: { source: CitationSource; onClose: () => void }) {
  useDismiss(true, onClose);

  return (
    <>
      <div className="inspect-backdrop open" onClick={onClose} />
      <aside className="inspect-panel settings-panel open" aria-label={`Source ${source.n}`}>
        <div className="inspect-header">
          <h2>Source [{source.n}]</h2>
          <button type="button" className="ghost" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>
        <div className="settings-body">
          <p className="citation-source">{source.source}</p>
          <p className="citation-text">{source.text}</p>
        </div>
      </aside>
    </>
  );
}