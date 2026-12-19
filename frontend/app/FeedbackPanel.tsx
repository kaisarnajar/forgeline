"use client";

import { useEffect, useState } from "react";
import { errorText } from "./api";
import Panel from "./Panel";
import { ErrorNotice, Loading } from "./LoadState";

type Feedback = {
  id: number;
  question: string;
  answer: string;
  chunks: { path: string; start_line: number | null; score: number | null; text: string }[];
  at: string;
};

function FeedbackRow({ item }: { item: Feedback }) {
  return (
    <details className="feedback-row">
      <summary>
        <span className="feedback-question">{item.question}</span>
      </summary>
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
    </details>
  );
}

type Props = {
  open: boolean;
  onClose: () => void;
};

export default function FeedbackPanel({ open, onClose }: Props) {
  const [items, setItems] = useState<Feedback[] | null>(null); // null = loading
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (open) load();
  }, [open]);

  async function load() {
    setNotice("");
    try {
      const response = await fetch("/feedback");
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? "Could not read the feedback.");
      setItems(data);
    } catch (error) {
      setNotice(errorText(error));
    }
  }

  return (
    <>
      <Panel open={open} title="Feedback" onClose={onClose}>
        <div className="settings-body">
          <p className="settings-help">Answers rated 👎, with the document chunks they were built from.</p>
          {notice && <ErrorNotice message={notice} onRetry={load} />}
          {!items && !notice && <Loading />}
          {items?.length === 0 && <p className="settings-help">No 👎 yet.</p>}
          {items && items.length > 0 && (
            <div className="feedback-list">
              {items.map((item) => (
                <FeedbackRow key={item.id} item={item} />
              ))}
            </div>
          )}
        </div>
      </Panel>
    </>
  );
}