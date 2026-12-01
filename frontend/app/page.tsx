"use client";

// Forgeline chat page: sends each message to the backend and shows the reply
// as it streams in. Only the current message is sent; previous messages are not.

import { FormEvent, KeyboardEvent as ReactKeyboardEvent, useEffect, useRef, useState } from "react";

type ChatMessage = {
  // info = a note from Forgeline itself; tool = the model used a tool
  role: "user" | "assistant" | "error" | "info" | "tool";
  text: string;
  reasoning?: string; // a thinking model's reasoning, shown above its answer
};

// The backend's /models answer: downloaded Ollama models and the one in use.
type ModelList = {
  current: string;
  models: string[];
};

// One model call, as returned by the backend's /inspect (a list, oldest first).
type ModelCall = {
  time: string;
  request: { messages: { role: string; content: string }[] };
  response: unknown; // the streamed chunks merged into one response; null until one arrives
};

// A short line for the chat when the model uses a tool, e.g. "Used read_file: backend/main.py".
function describeTool(tool: { name: string; arguments: string }) {
  try {
    return `Used ${tool.name}: ${Object.values(JSON.parse(tool.arguments)).join(", ")}`;
  } catch {
    return `Used ${tool.name}`; // arguments weren't valid JSON
  }
}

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
  const [modelList, setModelList] = useState<ModelList | null>(null); // null = picker closed
  const bottomRef = useRef<HTMLDivElement>(null);

  function addMessage(role: ChatMessage["role"], text: string) {
    setMessages((prev) => [...prev, { role, text }]);
  }

  // /model: show the downloaded models to pick from.
  async function openModelPicker() {
    const response = await fetch("/models");
    const data = await response.json();
    if (!response.ok) return addMessage("error", `Error: ${data.detail}`);
    setModelList(data);
  }

  // Switch to the chosen model. This can take a few seconds while Ollama loads it,
  // so it uses the "loading" state to hold off new messages until it's done.
  async function chooseModel(name: string) {
    const current = modelList?.current;
    setModelList(null);
    if (name === current) return;

    setLoading(true);
    addMessage("info", `Switching to ${name}...`);
    try {
      const response = await fetch("/model", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail);
      addMessage("info", `Now using ${data.current}`);
    } catch (error) {
      addMessage("error", `Error: ${error instanceof Error ? error.message : String(error)}`);
    } finally {
      setLoading(false);
    }
  }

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

  // Slash commands typed in the chat box. Handled here, never sent to the model.
  // To add a command, add it to this list; suggestions pick it up automatically.
  const commands = [
    { name: "/inspect", description: "Show what was sent to the model and what it returned", run: openInspect },
    { name: "/clear", description: "Clear the chat and start fresh", run: clearChat, disabled: loading },
    { name: "/model", description: "Choose which Ollama model to use", run: openModelPicker, disabled: loading },
  ];

  // While typing "/..." (no space yet), suggest the commands that start with it.
  const suggestions =
    input.startsWith("/") && !input.includes(" ")
      ? commands.filter((command) => command.name.startsWith(input))
      : [];
  const [highlighted, setHighlighted] = useState(0); // index into suggestions

  function runCommand(command: (typeof commands)[number]) {
    if (command.disabled) return; // e.g. /clear while a reply streams; keep the text
    setInput("");
    command.run();
  }

  // Arrow keys move through suggestions, Tab completes, Enter runs.
  function onInputKeyDown(event: ReactKeyboardEvent<HTMLInputElement>) {
    if (modelList && event.key === "Escape") return setModelList(null); // close the model picker
    if (suggestions.length === 0) return;
    const current = suggestions[highlighted] ?? suggestions[0];
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setHighlighted((highlighted + step + suggestions.length) % suggestions.length);
    } else if (event.key === "Tab") {
      event.preventDefault();
      setInput(current.name);
    } else if (event.key === "Enter") {
      event.preventDefault();
      runCommand(current);
    }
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

  // Add a streamed piece to the reply's answer ("text") or reasoning,
  // starting a new reply if needed.
  function appendToReply(kind: "text" | "reasoning", piece: string) {
    setMessages((prev) => {
      const last = prev[prev.length - 1];
      const reply = last?.role === "assistant" ? last : { role: "assistant" as const, text: "" };
      const updated = { ...reply, [kind]: (reply[kind] ?? "") + piece };
      return last === reply ? [...prev.slice(0, -1), updated] : [...prev, updated];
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
    const command = commands.find((c) => c.name === text);
    if (command) {
      runCommand(command);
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
          if (data.tool) addMessage("tool", describeTool(data.tool));
          if (data.reasoning) appendToReply("reasoning", data.reasoning);
          if (data.text) appendToReply("text", data.text);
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
                    #{i + 1} {call.request.messages.findLast((m) => m.role === "user")?.content}
                  </span>
                  <span>{call.time}</span>
                </button>
                {i === expanded && (
                  <>
                    <h3 className="inspect-request">Request sent to the model</h3>
                    <pre className="inspect-request">{JSON.stringify(call.request, null, 2)}</pre>
                    <h3 className="inspect-response">Response from the model</h3>
                    {call.response === null ? (
                      <p>Waiting for the model...</p>
                    ) : (
                      <pre className="inspect-response">
                        {JSON.stringify(call.response, null, 2)}
                      </pre>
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
            {/* Open while the model is still thinking; folds up once the answer starts. */}
            {message.reasoning && (
              <details className="reasoning" open={!message.text}>
                <summary>{message.text ? "Thought process" : "Thinking..."}</summary>
                {message.reasoning}
              </details>
            )}
            {message.text}
          </div>
        ))}
        {/* Until the first piece of the reply arrives */}
        {loading && ["user", "tool"].includes(messages[messages.length - 1]?.role) && (
          <div className="message assistant">Thinking...</div>
        )}
        <div ref={bottomRef} />
      </main>

      <form id="chat-form" onSubmit={send}>
        {modelList && (
          <ul className="command-suggestions">
            {modelList.models.map((name) => (
              <li key={name}>
                <button
                  type="button"
                  className={name === modelList.current ? "active" : ""}
                  onClick={() => chooseModel(name)}
                >
                  {name === modelList.current ? "● " : "○ "}
                  {name}
                  {name === modelList.current && " (current)"}
                </button>
              </li>
            ))}
          </ul>
        )}
        {suggestions.length > 0 && (
          <ul className="command-suggestions">
            {suggestions.map((command, i) => (
              <li key={command.name}>
                <button
                  type="button"
                  className={i === highlighted ? "active" : ""}
                  onClick={() => runCommand(command)}
                  onMouseEnter={() => setHighlighted(i)}
                >
                  <strong>{command.name}</strong> {command.description}
                </button>
              </li>
            ))}
          </ul>
        )}
        <input
          id="chat-input"
          value={input}
          onChange={(event) => {
            setInput(event.target.value);
            setHighlighted(0);
          }}
          onKeyDown={onInputKeyDown}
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
