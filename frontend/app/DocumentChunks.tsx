import { useEffect, useState } from "react";
import { errorText } from "./api";

type Chunk = {
  page: number | null;
  start_line: number;
  end_line: number;
  section: string | null;
  symbol: string | null;
  text: string;
  flagged: boolean; // looks like a prompt injection
  safe_score: number | null;
  left_out: boolean; // under the safety threshold, so search never returns it
};

// The chunks the index stores for one file (path is relative to the workspace): exactly what a search can return.
export default function DocumentChunks({ path }: { path: string }) {
  const [chunks, setChunks] = useState<Chunk[] | null>(null);
  const [problem, setProblem] = useState("");

  useEffect(() => {
    fetch(`/index/chunks?path=${encodeURIComponent(path)}`)
      .then(async (response) => {
        if (!response.ok) throw new Error((await response.json()).detail);
        setChunks(await response.json());
      })
      .catch((error) => setProblem(errorText(error)));
  }, [path]);

  if (problem) return <p className="settings-warning">{problem}</p>;
  if (!chunks) return <p className="settings-help">Loading chunks…</p>;
  return (
    <ol className="chunk-list">
      {chunks.map((chunk, i) => (
        <li key={i} className={`chunk ${chunk.left_out ? "left-out" : ""}`}>
          <div className="chunk-head">
            <strong>#{i + 1}</strong>
            <span>{where(chunk)}</span>
            {chunk.flagged && <span className="chunk-badge warn">flagged</span>}
            {chunk.left_out && <span className="chunk-badge warn">left out</span>}
            {chunk.safe_score !== null && <span className="chunk-score">safety {Math.round(chunk.safe_score)}%</span>}
          </div>
          <pre className="chunk-text">{chunk.text}</pre>
        </li>
      ))}
    </ol>
  );
}

function where(chunk: Chunk) {
  const parts = [];
  if (chunk.page !== null) parts.push(`page ${chunk.page}`);
  parts.push(chunk.start_line === chunk.end_line ? `line ${chunk.start_line}` : `lines ${chunk.start_line}–${chunk.end_line}`);
  if (chunk.section) parts.push(chunk.section);
  if (chunk.symbol) parts.push(chunk.symbol);
  return parts.join(" · ");
}
