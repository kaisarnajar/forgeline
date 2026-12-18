"use client";

import { useEffect, useState } from "react";
import StatTile from "./StatTile";

type Stats = {
  state: string;
  problem: string;
  files: number;
  attached: number;
  chunks: number;
  size_kb: number;
  embedding_model: string;
  last_run: string | null;
  last_scan: string | null; // checked for changes, every minute, even when nothing changed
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

export function ago(time: string | null) {
  if (time === null) return "never";
  const seconds = (Date.now() - Date.parse(time)) / 1000;
  if (seconds < 90) return `${Math.round(seconds)} s ago`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 172800) return `${Math.round(seconds / 3600)} h ago`;
  return `${Math.round(seconds / 86400)} days ago`;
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

export default function IndexCard({ open }: { open: boolean }) {
  const [stats, setStats] = useState<Stats | null>(null);
  const [note, setNote] = useState("");

  useEffect(() => {
    if (open) load();
  }, [open]);

  async function load() {
    setNote("");
    const response = await fetch("/index");
    const data = await response.json();
    if (!response.ok) return setNote(data.detail ?? "Could not read the index.");
    setStats(data);
  }

  // While the indexer runs, the numbers change, so ask again every few seconds.
  useEffect(() => {
    if (!open || stats?.state !== "indexing") return;
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, [open, stats?.state]);

  async function reindex() {
    setNote("");
    const response = await fetch("/index", { method: "POST" });
    const data = await response.json();
    if (!response.ok) return setNote(data.detail ?? "Could not start indexing.");
    if (!data.started) return setNote("Already indexing.");
    if (stats) setStats({ ...stats, state: "indexing" });
  }

  if (!stats) return note ? <p className="settings-warning">{note}</p> : null;

  return (
    <div className="index-card">
      <div className="index-head">
        <strong>Search index</strong>
        <span className={`index-state ${stats.state}`}>{stats.state}</span>
        <button type="button" className="ghost index-reindex" onClick={reindex} disabled={stats.state === "indexing"}>
          {stats.state === "indexing" ? "Indexing…" : "Re-index now"}
        </button>
      </div>
      {stats.problem && <p className="index-problem">{stats.problem}</p>}
      {stats.shrank && <p className="index-problem">The index shrank since the last run: files may have been removed.</p>}
      {note && <p className="index-note">{note}</p>}
      <div className="stat-tiles">
        <StatTile value={stats.files} label="Files" />
        <StatTile value={stats.attached} label="Attached" />
        <StatTile value={stats.chunks} label={`Chunks · ${stats.size_kb} KB`} />
        <StatTile value={ago(stats.last_run)} label="Last indexed" />
        <StatTile value={ago(stats.last_scan)} label="Last scanned" />
      </div>
      <details className="index-details">
        <summary>Details</summary>
        {line("Embedding model", stats.embedding_model)}
        {line("Index lag (p95)", stats.p95_lag === null ? null : `${stats.p95_lag.toFixed(1)} s`)}
        {line("Flagged chunks", stats.flagged)}
        {line("Left out (unsafe)", stats.not_safe)}
        {line("Stale embeddings", stats.stale)}
        {line("Search p50 top score", stats.p50_top === null ? null : stats.p50_top.toFixed(2))}
        {line("Search p99 time", stats.p99_ms === null ? null : `${Math.round(stats.p99_ms)} ms`)}
        {line("Refusals", percent(stats.refusals))}
        {line("Answers with citations", percent(stats.citations))}
      </details>
    </div>
  );
}
