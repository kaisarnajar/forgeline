"use client";

import { useState } from "react";

type Feedback = {
  id: number;
  kind: string | null;
  question: string;
  answer: string;
  reason: string;
  chunks: { path: string; start_line: number | null; score: number | null; text: string }[];
  eval_added: boolean;
  at: string;
};

const KIND_LABELS: Record<string, string> = {
  retrieval: "retrieval miss",
  grounding: "weak grounding",
  synthesis: "synthesis error",
};

function FeedbackRow({ item }: { item: Feedback }) {
  const [added, setAdded] = useState(item.eval_added);
  const [note, setNote] = useState("");

  async function addToEval() {
    const response = await fetch(`/feedback/${item.id}/eval`, { method: "POST" });
    if (!response.ok) return setNote("Could not add it to the eval.");
    setAdded(true);
    setNote("Added to the eval's golden set.");
  }

  return (
    <details className="feedback-row">
      <summary>
        <span className="feedback-question">{item.question}</span>
        <span className="feedback-kind">{item.kind ? KIND_LABELS[item.kind] ?? item.kind : "unlabelled"}</span>
      </summary>
      {item.reason && <p className="feedback-reason">Why: {item.reason}</p>}
      <p className="feedback-label">Chunks found</p>
      {item.chunks.length === 0 && <p className="feedback-empty">No document chunks.</p>}
      {item.chunks.map((chunk, i) => (
        <div key={i} className="feedback-chunk">
          <strong>
            {chunk.path}
            {chunk.start_line ? `:${chunk.start_line}` : ""}
            {chunk.score !== null ? ` · ${chunk.score.toFixed(2)}` : ""}
          </strong>
          <p>{chunk.text}</p>
        </div>
      ))}
      <p className="feedback-label">Answer</p>
      <pre className="feedback-answer">{item.answer}</pre>
      <button type="button" onClick={addToEval} disabled={added}>
        {added ? "In the eval" : "Add to eval"}
      </button>
      {note && <p className="index-note">{note}</p>}
    </details>
  );
}

export default function FeedbackList({ text }: { text: string }) {
  const items: Feedback[] = JSON.parse(text);
  if (items.length === 0) return <p>No 👎 yet.</p>;
  return (
    <div className="feedback-list">
      <strong>{items.length} 👎</strong>
      {items.map((item) => (
        <FeedbackRow key={item.id} item={item} />
      ))}
    </div>
  );
}
