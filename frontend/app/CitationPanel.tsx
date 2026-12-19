import Panel from "./Panel";
import { CitationSource } from "./types";

export default function CitationPanel({ source, onClose }: { source: CitationSource; onClose: () => void }) {
  return (
    <Panel open title={`Source [${source.n}]`} onClose={onClose}>
      <div className="settings-body">
        <p className="citation-source">{source.source}</p>
        <p className="citation-text">{source.text}</p>
      </div>
    </Panel>
  );
}
