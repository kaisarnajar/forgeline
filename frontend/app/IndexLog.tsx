import { useEffect, useState } from "react";
import { ErrorNotice, Loading } from "./LoadState";
import { errorText } from "./api";
import { ago } from "./IndexCard";

type FileEntry = {
  path: string;
  status: "indexed" | "skipped";
  at: string;
  reason?: string; // why a skipped file couldn't be read
  steps?: [string, number][]; // [step name, ms], in the order they ran
  ms?: number;
  chunks?: number;
  ocr_pages?: number;
  masked?: string[]; // kinds of secret replaced with a placeholder
};

// One row per file the indexer read lately: how long each step took, and what it found or skipped.
export default function IndexLog({ open }: { open: boolean }) {
  const [entries, setEntries] = useState<FileEntry[] | null>(null);
  const [problem, setProblem] = useState("");

  useEffect(() => {
    if (open) load();
  }, [open]);

  async function load() {
    setProblem("");
    try {
      const response = await fetch("/index/log");
      if (!response.ok) throw new Error((await response.json()).detail);
      setEntries(await response.json());
    } catch (error) {
      setProblem(errorText(error));
    }
  }

  return (
    <section className="settings-section">
      <h3>
        Recent indexing
        <button type="button" className="ghost index-log-refresh" onClick={load}>
          Refresh
        </button>
      </h3>
      <p className="settings-help">One row each time a file is read into the index. Unchanged files aren&apos;t read again, so they don&apos;t appear.</p>
      {problem && <ErrorNotice message={problem} onRetry={load} />}
      {!entries && !problem && <Loading />}
      {entries?.length === 0 && <p className="settings-help">Nothing indexed yet.</p>}
      {entries && entries.length > 0 && (
        <ul className="index-log">
          {entries.map((entry, i) => (
            <li key={i}>
              <details>
                <summary>
                  <span className={`index-log-dot ${entry.status}`} title={entry.status} aria-hidden />
                  <span className="index-log-path">{entry.path}</span>
                  <span className="index-log-meta">{summaryText(entry)}</span>
                </summary>
                <FileDetails entry={entry} />
              </details>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function FileDetails({ entry }: { entry: FileEntry }) {
  if (entry.status === "skipped") return <p className="settings-warning">{entry.reason}</p>;
  const steps = entry.steps ?? [];
  const longest = Math.max(1, ...steps.map(([, ms]) => ms));
  return (
    <div className="index-log-details">
      {steps.map(([name, ms]) => (
        <div key={name} className="index-log-step">
          <span>{name === "read" && entry.ocr_pages ? `read (OCR ${pages(entry.ocr_pages)})` : name}</span>
          <span className="index-log-bar">
            <span style={{ width: `${(ms / longest) * 100}%` }} />
          </span>
          <span>{duration(ms)}</span>
        </div>
      ))}
      {entry.masked && entry.masked.length > 0 && (
        <p className="settings-help">Masked before indexing: {entry.masked.join(", ")}.</p>
      )}
    </div>
  );
}

function summaryText(entry: FileEntry) {
  const when = ago(entry.at);
  if (entry.status === "skipped") return `skipped · ${when}`;
  const parts = [`${entry.chunks} ${entry.chunks === 1 ? "chunk" : "chunks"}`, duration(entry.ms ?? 0)];
  if (entry.ocr_pages) parts.push(`OCR ${pages(entry.ocr_pages)}`);
  if (entry.masked?.length) parts.push("masked");
  parts.push(when);
  return parts.join(" · ");
}

function pages(count: number) {
  return count === 1 ? "1 page" : `${count} pages`;
}

function duration(ms: number) {
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}
