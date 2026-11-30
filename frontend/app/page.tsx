"use client";

// Forgeline chat page: sends each message to the backend and shows the reply
// as it streams in. Only the current message is sent; previous messages are not.

import { FormEvent, useEffect, useRef, useState } from "react";

type ChatMessage = {
  role: "user" | "assistant" | "error";
  text: string;
};

// One model call, as returned by the backend's /inspect (a list, oldest first).
type ModelCall = {
  time: string;
  request: { messages: { content: string }[] };
  response: unknown; // the streamed chunks merged into one response; null until one arrives
};

export default function ChatPage() {
  // A new id on every page load (and on Clear), so each starts a fresh chat and Inspect list.
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID());
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [calls, setCalls] = useState<ModelCall[] | null>(null); // null = not loaded yet
  const [inspectOpen, setInspectOpen] = useState(false);
  // Which call is expanded in the panel: null = the newest one, -1 = none.
  const [selected, setSelected] = useState<number | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  async function refreshInspect() {
    const response = await fetch(`/inspect?session_id=${sessionId}`);
    setCalls(await response.json());
  }

  function openInspect() {
    setInspectOpen(true); // slide in right away; the data fills in when it arrives
    setSelected(null);
    refreshInspect();
  }

  const expanded = selected ?? (calls ? calls.length - 1 : -1);

  // Start a fresh chat, like refreshing the page. Not while a reply is streaming.
  function clearChat() {
    if (loading) return;
    setSessionId(crypto.randomUUID());
    setMessages([]);
    setCalls([]);
  }

  // While the panel is open and a reply is streaming, refresh it twice a second.
  // One last refresh when streaming ends picks up the final chunk (token usage).
  useEffect(() => {
    if (!inspectOpen || !loading) return;
    const timer = setInterval(refreshInspect, 500);
    return () => {
      clearInterval(timer);
      refreshInspect();
    };
  }, [inspectOpen, loading]);

  // Add a piece of streamed text to the reply, starting a new reply if needed.
  function appendToReply(text: string) {
    setMessages((prev) => {
      const last = prev[prev.length - 1];
      if (last?.role === "assistant") {
        return [...prev.slice(0, -1), { ...last, text: last.text + text }];
      }
      return [...prev, { role: "assistant", text }];
    });
  }

  // Close the Inspect panel with the Escape key.
  useEffect(() => {
    if (!inspectOpen) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setInspectOpen(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [inspectOpen]);

  // Keep the newest message in view.
  useEffect(() => {
    bottomRef.current?.scrollIntoView();
  }, [messages, loading]);

  async function send(event: FormEvent) {
    event.preventDefault();
    const text = input.trim();
    // Shortcuts: handled here, not sent to the model.
    if (text === "/inspect") {
      setInput("");
      openInspect();
      return;
    }
    if (text === "/clear" && !loading) {
      setInput("");
      clearChat();
      return;
    }
    if (!text || loading) return;

    setInput("");
    setLoading(true);
    setMessages((prev) => [...prev, { role: "user", text }]);

    try {
      const response = await fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: [{ role: "user", content: text }],
          session_id: sessionId,
        }),
      });
      if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`);

      // Read the Server-Sent Events: "data: {json}" blocks separated by a blank line.
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const events = buffer.split("\n\n");
        buffer = events.pop() ?? ""; // the last part may be incomplete; keep it
        for (const event of events) {
          const data = JSON.parse(event.replace(/^data: /, ""));
          if (data.error) throw new Error(data.error);
          appendToReply(data.text);
        }
      }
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
        <div className="header-buttons">
          <button type="button" onClick={clearChat} disabled={loading}>
            Clear
          </button>
          <button type="button" onClick={openInspect}>
            Inspect
          </button>
        </div>
      </header>

      {/* Clicking anywhere outside the panel (on this backdrop) closes it. */}
      <div
        className={`inspect-backdrop ${inspectOpen ? "open" : ""}`}
        onClick={() => setInspectOpen(false)}
      />

      {/* Always rendered so it can slide out; the "open" class shows it. */}
      <aside className={`inspect-panel ${inspectOpen ? "open" : ""}`}>
        <button type="button" onClick={() => setInspectOpen(false)}>
          Close
        </button>
        {!calls ? (
          <p>Loading...</p>
        ) : calls.length === 0 ? (
          <p>No model calls yet.</p>
        ) : (
          // Newest call first; click one to show or hide its request and response.
          <ol className="inspect-list">
            {calls.map((call, i) => (
              <li key={i}>
                <button
                  type="button"
                  className={`inspect-item ${i === expanded ? "open" : ""}`}
                  onClick={() => setSelected(i === expanded ? -1 : i)}
                >
                  <span className="inspect-item-title">
                    #{i + 1} {call.request.messages.at(-1)?.content}
                  </span>
                  <span>{call.time}</span>
                </button>
                {i === expanded && (
                  <>
                    <h3>Request sent to the model</h3>
                    <pre>{JSON.stringify(call.request, null, 2)}</pre>
                    <h3>Response from the model</h3>
                    {call.response === null ? (
                      <p>Waiting for the model...</p>
                    ) : (
                      <pre>{JSON.stringify(call.response, null, 2)}</pre>
                    )}
                  </>
                )}
              </li>
            )).reverse()}
          </ol>
        )}
      </aside>

      <main id="messages">
        {messages.map((message, i) => (
          <div key={i} className={`message ${message.role}`}>
            {message.text}
          </div>
        ))}
        {/* Until the first piece of the reply arrives */}
        {loading && messages[messages.length - 1]?.role === "user" && (
          <div className="message assistant">Thinking...</div>
        )}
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
        {/* Not disabled while loading, so Enter still works for /inspect.
            send() ignores normal messages until the reply is done. */}
        <button type="submit">Send</button>
      </form>
    </>
  );
}
