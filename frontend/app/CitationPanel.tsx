import { useEffect, useRef, useState } from "react";
import { useDismiss } from "./hooks";
import { CitationSource } from "./types";

export default function CitationPanel({ source, onClose }: { source: CitationSource; onClose: () => void }) {
  const [shown, setShown] = useState(false);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useDismiss(true, close);

  useEffect(() => {
    const frame = requestAnimationFrame(() => setShown(true));
    return () => {
      cancelAnimationFrame(frame);
      if (closeTimer.current) clearTimeout(closeTimer.current);
    };
  }, []);

  function close() {
    setShown(false);
    closeTimer.current = setTimeout(onClose, 250); // after the panel and backdrop transitions
  }

  return (
    <>
      <div className={`inspect-backdrop ${shown ? "open" : ""}`} onClick={close} />
      <aside className={`inspect-panel settings-panel ${shown ? "open" : ""}`} aria-label={`Source ${source.n}`}>
        <div className="inspect-header">
          <h2>Source [{source.n}]</h2>
          <button type="button" className="ghost" onClick={close} aria-label="Close">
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