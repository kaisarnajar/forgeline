"use client";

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