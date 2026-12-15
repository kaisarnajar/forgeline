"use client";

import { useEffect, useState } from "react";

type Stats = {
  state: string;
  problem: string;
  files: number;
  attached: number;
  chunks: number;
  size_kb: number;
  embedding_model: string;
  last_lag: number | null;
  flagged: number;
  not_safe: number;
  stale: number;
  p50_top: number | null;
  p99_ms: number | null;
  refusals: number | null;
  citations: number | null;
  p95_lag: number | null;
  shrank: boolean;
};

function ago(seconds: number | null) {
  if (seconds === null) return "never";
  if (seconds < 90) return `${Math.round(seconds)} s ago`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`;
  return `${Math.round(seconds / 3600)} h ago`;
}

function percent(value: number | null) {
  return value === null ? null : `${Math.round(value * 100)}%`;
}

function line(label: string, value: string | number | null) {
  if (value === null) return null;
  return (
    <div className="index-row">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

export default function IndexCard({ text }: { text: string }) {
  const [stats, setStats] = useState<Stats>(() => JSON.parse(text));
  const [note, setNote] = useState("");

  // While the indexer runs, the numbers change, so ask again every few seconds.
  useEffect(() => {
    if (stats.state !== "indexing") return;
    const timer = setInterval(async () => {
      const response = await fetch("/index");
      if (response.ok) setStats(await response.json());
    }, 3000);
    return () => clearInterval(timer);
  }, [stats.state]);

  async function reindex() {
    setNote("");
    const response = await fetch("/index", { method: "POST" });
    const data = await response.json();
    if (!response.ok) return setNote(data.detail ?? "Could not start indexing.");
    if (!data.started) return setNote("Already indexing.");
    setStats({ ...stats, state: "indexing" });
  }

  return (
    <div className="index-card">
      <div className="index-head">
        <strong>Document index</strong>
        <span className={`index-state ${stats.state}`}>{stats.state}</span>
      </div>
      {stats.problem && <p className="index-problem">{stats.problem}</p>}
      {line("Files", stats.files)}
      {line("Attached", stats.attached)}
      {line("Chunks", `${stats.chunks} · ${stats.size_kb} KB`)}
      {line("Embedding model", stats.embedding_model)}
      {line("Last indexed", ago(stats.last_lag))}
      {line("Newest run lag", stats.p95_lag === null ? null : `${stats.p95_lag.toFixed(1)} s`)}
      {line("Flagged chunks", stats.flagged)}
      {line("Left out (unsafe)", stats.not_safe)}
      {line("Stale embeddings", stats.stale)}
      {line("Search p50 top score", stats.p50_top === null ? null : stats.p50_top.toFixed(2))}
      {line("Search p99 time", stats.p99_ms === null ? null : `${Math.round(stats.p99_ms)} ms`)}
      {line("Refusals", percent(stats.refusals))}
      {line("Answers with citations", percent(stats.citations))}
      {stats.shrank && <p className="index-problem">The index shrank since the last run: files may have been removed.</p>}
      <button type="button" className="index-reindex" onClick={reindex} disabled={stats.state === "indexing"}>
        {stats.state === "indexing" ? "Indexing…" : "Re-index now"}
      </button>
      {note && <p className="index-note">{note}</p>}
    </div>
  );
}
