"use client";

// Forgeline chat page: sends each message to the backend and shows the reply.
// Only the current message is sent; previous messages are not.

import { FormEvent, useEffect, useRef, useState } from "react";

type ChatMessage = {
  role: "user" | "assistant" | "error";
  text: string;
};

// The last model call, as returned by the backend's /inspect.
type LastCall = {
  request: unknown;
  response: unknown;
};

export default function ChatPage() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [inspect, setInspect] = useState<LastCall | null>(null); // null = panel closed
  const bottomRef = useRef<HTMLDivElement>(null);

  async function openInspect() {
    const response = await fetch("/inspect");
    setInspect(await response.json());
  }

  // Keep the newest message in view.
  useEffect(() => {
    bottomRef.current?.scrollIntoView();
  }, [messages, loading]);

  async function send(event: FormEvent) {
    event.preventDefault();
    const text = input.trim();
    if (!text || loading) return;

    setInput("");
    if (text === "/inspect") {
      openInspect(); // shortcut: show the panel, don't send to the model
      return;
    }

    setLoading(true);
    setMessages((prev) => [...prev, { role: "user", text }]);

    try {
      const response = await fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: [{ role: "user", content: text }] }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);

      setMessages((prev) => [...prev, { role: "assistant", text: data.reply }]);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setMessages((prev) => [...prev, { role: "error", text: `Error: ${message}` }]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <header>
        Forgeline
        <button type="button" onClick={openInspect}>
          Inspect
        </button>
      </header>

      {inspect && (
        <aside className="inspect-panel">
          <button type="button" onClick={() => setInspect(null)}>
            Close
          </button>
          {inspect.request === null ? (
            <p>No model calls yet.</p>
          ) : (
            <>
              <h3>Request sent to the model</h3>
              <pre>{JSON.stringify(inspect.request, null, 2)}</pre>
              <h3>Response from the model</h3>
              {inspect.response === null ? (
                <p>Waiting for the model...</p>
              ) : (
                <pre>{JSON.stringify(inspect.response, null, 2)}</pre>
              )}
            </>
          )}
        </aside>
      )}

      <main id="messages">
        {messages.map((message, i) => (
          <div key={i} className={`message ${message.role}`}>
            {message.text}
          </div>
        ))}
        {loading && <div className="message assistant">Thinking...</div>}
        <div ref={bottomRef} />
      </main>

      <form id="chat-form" onSubmit={send}>
        <input
          id="chat-input"
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder="Ask something..."
          autoComplete="off"
          autoFocus
        />
        <button type="submit" disabled={loading}>
          Send
        </button>
      </form>
    </>
  );
}
