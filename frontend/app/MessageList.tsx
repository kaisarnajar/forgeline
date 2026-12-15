import { Ref, useState } from "react";
import FeedbackList from "./FeedbackList";
import IndexCard from "./IndexCard";
import Markdown from "./Markdown";
import PlanCard, { withInlineCode } from "./PlanCard";
import { ChatMessage } from "./types";

const EXAMPLE_PROMPTS = [
  "What files are in the workspace?",
  "Create a Python script that counts the words in a text file",
  "Write tests for a function that reverses a string",
  "Explain what an AI coding agent does",
];

// Messages after which the reply hasn't started yet, so "thinking" dots are shown.
const WAITING_AFTER = ["user", "tool", "plan", "agents", "section", "info", "notification"];

type Props = {
  messages: ChatMessage[];
  chatId: string;
  loading: boolean;
  onExample: (prompt: string) => void;
  listRef: Ref<HTMLElement>;
  onScroll: () => void;
};

export default function MessageList({ messages, chatId, loading, onExample, listRef, onScroll }: Props) {
  return (
    <main id="messages" ref={listRef} onScroll={onScroll}>
      {messages.length === 0 && !loading && (
        <div className="welcome">
          <span className="brand-mark large" aria-hidden="true">
            F
          </span>
          <h1>What are we building today?</h1>
          <p>
            Forgeline reads, writes and searches files in your workspace, and runs safe commands.
          </p>
          <div className="examples">
            {EXAMPLE_PROMPTS.map((prompt) => (
              <button key={prompt} type="button" className="example" onClick={() => onExample(prompt)}>
                {prompt}
              </button>
            ))}
          </div>
        </div>
      )}
      {messages.map((message, i) => (
        <Message
          key={i}
          message={message}
          chatId={chatId}
          question={[...messages.slice(0, i)].reverse().find((m) => m.role === "user")?.text ?? ""}
        />
      ))}
      {loading && WAITING_AFTER.includes(messages[messages.length - 1]?.role) && (
        <div className="message assistant thinking" aria-label="Thinking">
          <span />
          <span />
          <span />
        </div>
      )}
    </main>
  );
}

function Message({ message, chatId, question }: { message: ChatMessage; chatId: string; question: string }) {
  const [openCite, setOpenCite] = useState<number | null>(null);
  const cited = message.citations?.sources.find((source) => source.n === openCite);
  return (
    <div className={`message ${message.role}`}>
      {message.images && message.images.length > 0 && (
        <div className="message-images">
          {message.images.map((url, i) => (
            // eslint-disable-next-line @next/next/no-img-element -- a data URL, nothing for next/image to optimize
            <img key={i} src={url} alt={`Image ${i + 1}`} />
          ))}
        </div>
      )}
      {message.reasoning && (
        <details className="reasoning" open={!message.text}>
          <summary>{message.text ? "Thought process" : "Thinking..."}</summary>
          {message.reasoning}
        </details>
      )}
      {message.role === "assistant" ? (
        <>
          <Markdown text={message.text} citations={message.citations} onCite={setOpenCite} />
          {message.text && (
            <RateReply chatId={chatId} turn={message.turn} question={question} answer={message.text} />
          )}
          {cited && (
            <div className="citation-popup">
              <button type="button" className="citation-close" onClick={() => setOpenCite(null)}>
                Close
              </button>
              <strong>
                [{cited.n}] {cited.source}
              </strong>
              <p>{cited.text}</p>
            </div>
          )}
        </>
      ) : message.tasks ? (
        <PlanCard title={message.role === "agents" ? "Sub agents" : "Plan"} tasks={message.tasks} />
      ) : message.role === "notification" ? (
        <details>
          <summary>Sub agents finished: results sent to the main agent</summary>
          <pre>{message.text}</pre>
        </details>
      ) : message.role === "index" ? (
        <IndexCard text={message.text} />
      ) : message.role === "feedback" ? (
        <FeedbackList text={message.text} />
      ) : message.role === "section" ? (
        <span>{withInlineCode(message.text)}</span>
      ) : (
        message.text
      )}
    </div>
  );
}

const KINDS = [
  { value: "retrieval", label: "Retrieval miss: the right chunk wasn't found" },
  { value: "grounding", label: "Weak grounding: the answer isn't in the chunks" },
  { value: "synthesis", label: "Synthesis error: the chunks say something else" },
];

function RateReply({ chatId, turn, question, answer }: { chatId: string; turn?: number; question: string; answer: string }) {
  const [rated, setRated] = useState(0);
  const [asking, setAsking] = useState(false); // a 👎 is waiting for its reason and kind
  const [reason, setReason] = useState("");
  const [kind, setKind] = useState("retrieval");
  const [note, setNote] = useState("");

  async function send(rating: number) {
    const body = { chat_id: chatId, turn, rating, question, answer, reason, kind };
    const response = await fetch("/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok) return setNote("Could not save the rating.");
    setRated(rating);
    setAsking(false);
    setNote("");
  }

  if (rated !== 0) return <div className="rate-reply">Thanks for the {rated === 1 ? "👍" : "👎"}.</div>;
  return (
    <div className="rate-reply">
      <button type="button" className="rate-button" onClick={() => send(1)} aria-label="Good answer">
        👍
      </button>
      <button type="button" className="rate-button" onClick={() => setAsking(!asking)} aria-label="Bad answer">
        👎
      </button>
      {asking && (
        <div className="rate-reason">
          <select value={kind} onChange={(event) => setKind(event.target.value)}>
            {KINDS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <input
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            placeholder="What went wrong? (optional)"
          />
          <button type="button" onClick={() => send(-1)}>
            Send
          </button>
        </div>
      )}
      {note && <p className="index-note">{note}</p>}
    </div>
  );
}
