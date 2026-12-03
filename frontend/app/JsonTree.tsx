"use client";

import { useState } from "react";

const PREVIEW_CHARS = 60; // longer strings, or ones with line breaks, show cut short until clicked

function cut(text: string) {
  const line = text.split("\n")[0];
  return line.length > PREVIEW_CHARS ? `${line.slice(0, PREVIEW_CHARS)}…` : line;
}

// A folded object or array in one line, like [7 items] or { role: "tool", content: "1  def…" }.
function preview(value: object): string {
  if (Array.isArray(value)) return `[${value.length} item${value.length === 1 ? "" : "s"}]`;
  const record = value as Record<string, unknown>;
  if (typeof record.role === "string") {
    const content = typeof record.content === "string" && record.content ? `, content: "${cut(record.content)}"` : "";
    return `{ role: "${record.role}"${content} }`;
  }
  return `{ ${Object.keys(record).join(", ")} }`;
}

function JsonValue({ value }: { value: unknown }) {
  const [full, setFull] = useState(false);
  if (typeof value !== "string") {
    return <span className={`json-${value === null ? "null" : typeof value}`}>{String(value)}</span>;
  }
  if (cut(value) === value) return <span className="json-string">&quot;{value}&quot;</span>;
  return (
    <button type="button" className="json-string json-long" onClick={() => setFull(!full)}>
      &quot;{full ? value : cut(value)}&quot;
      {!full && <span className="json-hint"> ({value.length.toLocaleString()} chars)</span>}
    </button>
  );
}

// One key and its value; objects and arrays fold with a click.
function JsonNode({ name, value, open: startOpen }: { name: string; value: unknown; open: boolean }) {
  const [open, setOpen] = useState(startOpen);
  const key = <span className="json-key">{name}:</span>;
  if (value === null || typeof value !== "object") {
    return (
      <div className="json-row">
        {key} <JsonValue value={value} />
      </div>
    );
  }
  const entries = Object.entries(value);
  return (
    <div>
      <button type="button" className="json-row json-toggle" onClick={() => setOpen(!open)}>
        <span className="json-arrow">{open ? "▾" : "▸"}</span>
        {key} <span className="json-hint">{open && !Array.isArray(value) ? "" : preview(value)}</span>
      </button>
      {open && (
        <div className="json-children">
          {entries.map(([k, v]) => (
            <JsonNode key={k} name={k} value={v} open={false} />
          ))}
        </div>
      )}
    </div>
  );
}

// A JSON value as a foldable tree: only the first level is open to start.
export default function JsonTree({ name, value }: { name: string; value: unknown }) {
  return (
    <div className="json-tree">
      <JsonNode name={name} value={value} open />
    </div>
  );
}
