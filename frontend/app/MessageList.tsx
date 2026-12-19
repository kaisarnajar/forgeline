import { Ref, useEffect, useRef, useState } from "react";
import CitationPanel from "./CitationPanel";
import { friendlyToolText } from "./api";
import Icon from "./Icon";
import Markdown from "./Markdown";
import PlanCard, { withInlineCode } from "./PlanCard";
import { ChatMessage, CitationSource } from "./types";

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
  const [cited, setCited] = useState<CitationSource | null>(null);
  const [announced, setAnnounced] = useState("");
  const wasLoading = useRef(false);

  // Streamed text would be read out piece by piece, so the finished reply is announced once instead.
  useEffect(() => {
    if (wasLoading.current && !loading) {
      const reply = messages.findLast((m) => m.role === "assistant");
      setAnnounced(reply?.text ? `Forgeline replied: ${reply.text}` : "Forgeline finished.");
    }
    wasLoading.current = loading;
  }, [loading]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <>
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
        {toolRuns(messages).map(({ start, end }) => {
          const shown = messages.slice(start, end).map((message, offset) => (
            <Message
              key={start + offset}
              message={message}
              chatId={chatId}
              question={[...messages.slice(0, start + offset)].reverse().find((m) => m.role === "user")?.text ?? ""}
              final={isFinalAnswer(messages, start + offset, loading)}
              onCite={setCited}
            />
          ));
          if (end - start < 2) return shown;
          const latest = friendlyToolText(messages[end - 1].text);
          return (
            <details key={`tools-${start}`} className="tool-group">
              <summary>
                Used {end - start} tools <span className="tool-group-latest">· {latest}</span>
              </summary>
              {shown}
            </details>
          );
        })}
        {loading && WAITING_AFTER.includes(messages[messages.length - 1]?.role) && (
          <div className="message assistant thinking" role="status" aria-label="Thinking">
            <span />
            <span />
            <span />
          </div>
        )}
      </main>
      <p className="sr-only" aria-live="polite">
        {announced}
      </p>
      {cited && <CitationPanel source={cited} onClose={() => setCited(null)} />}
    </>
  );
}

// The last assistant message before the next question; while a reply streams, its turn isn't over yet.
function isFinalAnswer(messages: ChatMessage[], index: number, loading: boolean) {
  for (const later of messages.slice(index + 1)) {
    if (later.role === "user") return true;
    if (later.role === "assistant") return false;
  }
  return !loading;
}

// Splits the messages into runs: each run of tool calls in a row is one run, every other message is its own.
function toolRuns(messages: ChatMessage[]) {
  const runs: { start: number; end: number }[] = [];
  let i = 0;
  while (i < messages.length) {
    let end = i + 1;
    if (messages[i].role === "tool") while (messages[end]?.role === "tool") end++;
    runs.push({ start: i, end });
    i = end;
  }
  return runs;
}

function Message({
  message,
  chatId,
  question,
  final,
  onCite,
}: {
  message: ChatMessage;
  chatId: string;
  question: string;
  final: boolean;
  onCite: (source: CitationSource) => void;
}) {
  return (
    <div className={`message ${message.role}`} role={message.role === "error" ? "alert" : undefined}>
      {message.images && message.images.length > 0 && (
        <div className="message-images">
          {message.images.map((url, i) => (
            // eslint-disable-next-line @next/next/no-img-element -- a data URL, nothing for next/image to optimize
            <img key={i} src={url} alt={`Image ${i + 1}`} />
          ))}
        </div>
      )}
      {message.documents && message.documents.length > 0 && (
        <div className="document-chips message-documents">
          {message.documents.map((document) => (
            <div key={document.path} className="document-chip" title={document.path}>
              <span className="document-name">{document.name}</span>
            </div>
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
          <Markdown
            text={message.text}
            citations={message.citations}
            onCite={(n) => {
              const source = message.citations?.sources.find((item) => item.n === n);
              if (source) onCite(source);
            }}
          />
          {message.text && (
            <div className="reply-actions">
              <CopyReply text={message.text} />
              {final && <RateReply chatId={chatId} turn={message.turn} question={question} answer={message.text} />}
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
      ) : message.role === "section" ? (
        <span>{withInlineCode(message.text)}</span>
      ) : message.role === "tool" ? (
        <span className="tool-text">{friendlyToolText(message.text)}</span>
      ) : (
        message.text
      )}
    </div>
  );
}

function CopyReply({ text }: { text: string }) {
  const [copied, setCopied] = useState<boolean | null>(null);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setCopied(false); // the browser can refuse clipboard access
    }
    setTimeout(() => setCopied(null), 1500);
  }

  const label = copied === null ? "Copy reply" : copied ? "Copied" : "Can't copy";
  return (
    <button type="button" className="rate-button copy-reply" onClick={copy} aria-label={label} title={label}>
      <Icon name={copied ? "check" : "copy"} size={14} />
      {copied !== null && <span>{label}</span>}
    </button>
  );
}

function RateReply({ chatId, turn, question, answer }: { chatId: string; turn?: number; question: string; answer: string }) {
  const [rated, setRated] = useState(0);
  const [note, setNote] = useState("");

  // Clicking the chosen rating again takes it back.
  async function send(clicked: number) {
    const rating = clicked === rated ? 0 : clicked;
    const body = { chat_id: chatId, turn, rating, question, answer };
    const response = await fetch("/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok) return setNote("Could not save the rating.");
    setRated(rating);
    setNote("");
  }

  return (
    <div className="rate-reply">
      <button type="button" className="rate-button" onClick={() => send(1)} aria-label="Good answer" aria-pressed={rated === 1}>
        👍
      </button>
      <button type="button" className="rate-button" onClick={() => send(-1)} aria-label="Bad answer" aria-pressed={rated === -1}>
        👎
      </button>
      {rated !== 0 && <span className="rate-thanks">Thanks. Click again to take it back.</span>}
      {note && <p className="index-note">{note}</p>}
    </div>
  );
}
