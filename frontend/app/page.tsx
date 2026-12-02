"use client";

// Forgeline chat page: sends each message to the backend and shows the reply
// as it streams in. The whole chat so far is sent, so the model remembers earlier messages.

import { FormEvent, KeyboardEvent as ReactKeyboardEvent, useEffect, useRef, useState } from "react";
import InspectTurn, { Turn } from "./InspectTurn";
import Markdown from "./Markdown";

// Clickable starting points on the empty chat's welcome screen.
const EXAMPLE_PROMPTS = [
  "What files are in the workspace?",
  "Create a Python script that counts the words in a text file",
  "Write tests for a function that reverses a string",
  "Explain what an AI coding agent does",
];

type ChatMessage = {
  // info = a note from Forgeline itself; tool = the model used a tool
  role: "user" | "assistant" | "error" | "info" | "tool";
  text: string;
  reasoning?: string; // a thinking model's reasoning, shown above its answer
  // On the "info" note added when the chat was compressed: the summary that
  // replaces every message before this note.
  summary?: string;
};

// The backend's /models answer: downloaded Ollama models and the one in use.
type ModelList = {
  current: string;
  models: string[];
};

// Token counts from the model's latest call: what was sent (prompt) and what it wrote back.
type Usage = {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
};

// How close to the bottom (in pixels) the chat counts as "at the bottom", so
// it keeps following new text. Small, so even a short scroll up stops it.
const AT_BOTTOM_PX = 16;

// The color of each part in the token breakdown. Parts that also appear in
// Inspect use the same color there (blue = you, orange = tool calls, ...).
const PART_COLORS: Record<string, string> = {
  "System prompt": "var(--part-system)",
  "Tool definitions": "var(--part-tools)",
  "Summary of earlier messages": "var(--part-summary)",
  "Your messages": "var(--request)",
  "Model's answers": "var(--part-answers)",
  "Tool calls": "var(--tool-call)",
  "Tool results": "var(--tool-result)",
  Reply: "var(--response)",
};

function partColor(label: string) {
  return PART_COLORS[label] ?? "var(--part-system)";
}

// The token breakdown panel: {} while counting, then the backend's /tokens answer
// (each part of the latest model call and its tokens), or an error.
type TokenPanel = {
  parts?: { label: string; tokens: number }[];
  total?: number;
  error?: string;
  usage?: Usage; // the model call these counts are for, to know when they're out of date
};

// A short line for the chat when the model uses a tool, e.g. "Used read_file: backend/main.py".
// Only one argument is shown: the path, pattern, command or skill name if there
// is one (the model may list them in any order), never e.g. a whole file's content.
function describeTool(tool: { name: string; arguments: string }) {
  try {
    const args = JSON.parse(tool.arguments);
    const shown = args.path ?? args.pattern ?? args.command ?? args.skill ?? Object.values(args)[0];
    return `Used ${tool.name}: ${shown}`;
  } catch {
    return `Used ${tool.name}`; // arguments weren't valid JSON
  }
}

// The chat as the model sees it: the user's messages and the model's answers.
// Errors, notes from Forgeline and tool lines are only for the screen, and a
// reply's reasoning is left out, so they aren't sent.
// Once the chat has been compressed, the latest summary is sent in place of
// every message before it, followed by the messages since. (The backend's
// auto_compact sends the summary with the same wording, so keep them in sync.)
function toHistory(messages: ChatMessage[]) {
  const last = messages.findLastIndex((m) => m.summary);
  const summary =
    last === -1
      ? []
      : [{ role: "system", content: `Summary of the conversation so far: ${messages[last].summary}` }];
  const recent = messages
    .slice(last + 1)
    .filter((m) => (m.role === "user" || m.role === "assistant") && m.text)
    .map((m) => ({ role: m.role, content: m.text }));
  return [...summary, ...recent];
}

export default function ChatPage() {
  // A new id on every page load (and on Clear), so each starts a fresh chat and Inspect list.
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID());
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [turns, setTurns] = useState<Turn[] | null>(null); // for Inspect; null = not loaded yet
  const [inspectOpen, setInspectOpen] = useState(false);
  // Which call is expanded in the panel: null = the newest one, -1 = none.
  const [selected, setSelected] = useState<number | null>(null);
  const [modelList, setModelList] = useState<ModelList | null>(null); // null = picker closed
  const [currentModel, setCurrentModel] = useState(""); // shown in the header; "" = unknown
  const [modelHighlighted, setModelHighlighted] = useState(0); // index into modelList.models
  const modelPickerRef = useRef<HTMLUListElement>(null);
  // The latest call's token counts. Its total is how many tokens the chat takes up
  // right now, since every call sends the whole chat. null = no reply yet.
  const [usage, setUsage] = useState<Usage | null>(null);
  // What the model has written for the latest reply, counted in two parts:
  // replyTokens is the exact count for its finished agent steps (each step reports
  // its completion_tokens when it ends); streamedTokens counts the pieces of the
  // step still streaming (Ollama sends about one token per piece). Their sum is
  // the ↓ number, so it counts up live and is exact when the reply ends.
  const [replyTokens, setReplyTokens] = useState(0);
  const [streamedTokens, setStreamedTokens] = useState(0);
  // The token breakdown: its data (kept after closing, so it can fade out) and whether it's open.
  const [tokenPanel, setTokenPanel] = useState<TokenPanel | null>(null);
  const [tokenPanelOpen, setTokenPanelOpen] = useState(false);
  const statusLineRef = useRef<HTMLDivElement>(null); // holds the token panel and the count that opens it
  const messagesRef = useRef<HTMLElement>(null);
  // Whether the chat is scrolled to the bottom, so new text should keep it there.
  // A ref, not state: it changes on every scroll and nothing needs to re-render.
  const atBottomRef = useRef(true);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // Grow the chat box with its text (up to the CSS max-height), and shrink it back after sending.
  useEffect(() => {
    const box = inputRef.current;
    if (!box) return;
    box.style.height = "auto"; // reset first, so it can shrink
    box.style.height = `${box.scrollHeight}px`; // no border of its own: the composer card has it
  }, [input]);

  // The model in use, for the header badge. If the backend can't list models
  // (e.g. it isn't using Ollama), the badge just stays hidden.
  useEffect(() => {
    fetch("/models")
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => data && setCurrentModel(data.current))
      .catch(() => {});
  }, []);

  function addMessage(role: ChatMessage["role"], text: string) {
    setMessages((prev) => [...prev, { role, text }]);
  }

  // /model: show the downloaded models to pick from.
  async function openModelPicker() {
    const response = await fetch("/models");
    const data = await response.json();
    if (!response.ok) return addMessage("error", `Error: ${data.detail}`);
    setModelList(data);
    setCurrentModel(data.current);
    setModelHighlighted(Math.max(0, data.models.indexOf(data.current))); // start on the current model
    inputRef.current?.focus(); // arrow keys and Enter work from the chat box, also when opened from the header
  }

  // Close the model picker without choosing, and put the cursor back in the chat box.
  function closeModelPicker() {
    setModelList(null);
    inputRef.current?.focus();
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
      setCurrentModel(data.current);
    } catch (error) {
      addMessage("error", `Error: ${error instanceof Error ? error.message : String(error)}`);
    } finally {
      setLoading(false);
    }
  }

  async function refreshInspect() {
    const response = await fetch(`/inspect?session_id=${sessionId}`);
    setTurns(await response.json());
  }

  function openInspect() {
    setInspectOpen(true); // slide in right away; the data fills in when it arrives
    setSelected(null);
    refreshInspect();
  }

  const expanded = selected ?? (turns ? turns.length - 1 : -1);

  // /compact: summarize the whole chat now, like auto-compact does once it's too
  // big. The note it adds carries the summary, so toHistory sends the summary
  // instead of every message before it from then on.
  async function compactChat() {
    const history = toHistory(messages);
    if (history.length === 0) return addMessage("info", "Nothing to compact yet: send a message first.");

    setLoading(true);
    setTokenPanelOpen(false); // its numbers are about to change
    // Shown only while compacting: replaced by the result (or an error) when it's done.
    const progress: ChatMessage = { role: "info", text: "Compacting the chat..." };
    const replaceProgress = (result: ChatMessage) =>
      setMessages((prev) => [...prev.filter((m) => m !== progress), result]);
    setMessages((prev) => [...prev, progress]);
    try {
      const response = await fetch("/compact", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: history, session_id: sessionId }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail);
      const note = "Compacted: the earlier messages were summarized to save space.";
      replaceProgress({ role: "info", text: note, summary: data.summary });
      if (data.tokens) {
        // The chat is now just the system prompt, tools and summary; no reply yet.
        setUsage({ prompt_tokens: data.tokens, completion_tokens: 0, total_tokens: data.tokens });
        setReplyTokens(0);
      }
    } catch (error) {
      replaceProgress({ role: "error", text: `Error: ${error instanceof Error ? error.message : String(error)}` });
    } finally {
      setLoading(false);
    }
  }

  // Start a fresh chat, like refreshing the page. Not while a reply is streaming.
  function clearChat() {
    if (loading) return;
    setSessionId(crypto.randomUUID());
    setMessages([]);
    setTurns([]);
    setUsage(null);
    setTokenPanelOpen(false);
    atBottomRef.current = true;
  }

  // /tokens: say how many tokens the current chat takes up.
  // /tokens, or a click on the token line: open (or close) the breakdown of where
  // the latest model call's tokens went. The backend measures each part, which
  // takes a moment, so the panel shows "Counting..." first.
  // The counts are kept, so opening it again for the same reply is instant;
  // they're counted again only after a new model call (usage changes).
  async function showTokens() {
    if (tokenPanelOpen) return setTokenPanelOpen(false); // a second click closes it
    if (!usage) return addMessage("info", "No tokens yet: send a message first.");
    setTokenPanelOpen(true);
    if (tokenPanel?.parts && tokenPanel.usage === usage) return; // already counted
    setTokenPanel({});
    const countedFor = usage;
    const response = await fetch(`/tokens?session_id=${sessionId}`);
    const data = await response.json();
    // Errors aren't kept (no usage on them), so the next open tries again.
    setTokenPanel(response.ok ? { ...data, usage: countedFor } : { error: data.detail });
  }

  // Slash commands typed in the chat box. Handled here, never sent to the model.
  // To add a command, add it to this list; suggestions pick it up automatically.
  const commands = [
    { name: "/inspect", description: "Show what was sent to the model and what it returned", run: openInspect },
    { name: "/clear", description: "Clear the chat and start fresh", run: clearChat, disabled: loading },
    { name: "/model", description: "Choose which Ollama model to use", run: openModelPicker, disabled: loading },
    { name: "/tokens", description: "Show where the chat's tokens go", run: showTokens },
    { name: "/compact", description: "Summarize the chat now to free up space", run: compactChat, disabled: loading },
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

  // Enter sends and Shift+Enter starts a new line. While suggestions or the model
  // picker show, arrow keys move through them and Enter picks; Tab completes a command.
  function onInputKeyDown(event: ReactKeyboardEvent<HTMLTextAreaElement>) {
    if (modelList && modelList.models.length > 0) {
      const count = modelList.models.length;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const step = event.key === "ArrowDown" ? 1 : -1;
        setModelHighlighted((modelHighlighted + step + count) % count);
        return;
      }
      if (event.key === "Enter" && !event.nativeEvent.isComposing) {
        event.preventDefault();
        chooseModel(modelList.models[modelHighlighted]);
        return;
      }
    }
    if (suggestions.length === 0) {
      // isComposing: Enter that confirms a word in an input method (e.g. Japanese) shouldn't send.
      if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
        event.preventDefault();
        event.currentTarget.form?.requestSubmit();
      }
      return;
    }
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

  // Close the token breakdown like a popover: on Escape, or on a click anywhere
  // outside it. Clicks on the token count are left alone: it toggles the panel itself.
  useEffect(() => {
    if (!tokenPanelOpen) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setTokenPanelOpen(false);
    }
    function onPointerDown(event: PointerEvent) {
      // The status line spans the full width, so check for the panel and the count
      // themselves: a click on the empty rest of that line closes the panel too.
      const target = event.target as Element;
      const onPanelOrCount = statusLineRef.current?.contains(target) && target.closest(".token-panel, .status-text");
      if (!onPanelOrCount) setTokenPanelOpen(false);
    }
    window.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [tokenPanelOpen]);

  // Close the model picker like a dropdown menu: on Escape (wherever the focus is)
  // or on a click anywhere outside it.
  useEffect(() => {
    if (!modelList) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") closeModelPicker();
    }
    function onPointerDown(event: PointerEvent) {
      if (!modelPickerRef.current?.contains(event.target as Node)) closeModelPicker();
    }
    window.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [modelList]);

  // Close the Inspect panel with the Escape key.
  useEffect(() => {
    if (!inspectOpen) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setInspectOpen(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [inspectOpen]);

  // Keep the newest message in view, but only while the user is at the bottom:
  // if they scroll up to read, new text doesn't pull them back down.
  useEffect(() => {
    const list = messagesRef.current;
    if (list && atBottomRef.current) list.scrollTop = list.scrollHeight;
  }, [messages, loading]);

  // Follow new text again once the user scrolls back to the bottom.
  function onMessagesScroll() {
    const list = messagesRef.current;
    if (!list) return;
    atBottomRef.current = list.scrollHeight - list.scrollTop - list.clientHeight < AT_BOTTOM_PX;
  }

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
    sendMessage(text);
  }

  // Send a message to the model and stream its reply into the chat. Used by the
  // chat box and by the example prompts on the welcome screen.
  async function sendMessage(text: string) {
    setLoading(true);
    setStreamedTokens(0);
    setReplyTokens(0);
    setTokenPanelOpen(false); // its numbers are about to change
    atBottomRef.current = true; // sending jumps to the bottom, so the reply is in view
    setMessages((prev) => [...prev, { role: "user", text }]);

    try {
      const response = await fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: toHistory([...messages, { role: "user", text }]),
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
          if (data.reasoning || data.text) setStreamedTokens((n) => n + 1);
          if (data.usage) {
            // A step ended: swap its estimate for the exact count (including tool calls,
            // which cost tokens but arrive in one piece).
            setUsage(data.usage);
            setReplyTokens((n) => n + data.usage.completion_tokens);
            setStreamedTokens(0);
          }
          if (data.summary) {
            // Auto-compact ran before this message reached the model: the summary
            // replaces everything before the message just sent, so the note goes
            // right before it (toHistory sends the summary, then what follows).
            const note = "The chat got long, so the earlier messages were summarized to save space.";
            setMessages((prev) => {
              const sent = prev.findLastIndex((m) => m.role === "user");
              return [...prev.slice(0, sent), { role: "info", text: note, summary: data.summary }, ...prev.slice(sent)];
            });
          }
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
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            F
          </span>
          Forgeline
          {/* The model in use; clicking it opens the model picker, like /model. */}
          {currentModel && (
            <button
              type="button"
              className="model-badge"
              onClick={openModelPicker}
              disabled={loading}
              title="Change model (/model)"
            >
              {currentModel}
            </button>
          )}
        </div>
        <div className="header-buttons">
          <button type="button" className="ghost" onClick={clearChat} disabled={loading}>
            New chat
          </button>
          <button type="button" className="ghost" onClick={openInspect}>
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
        <div className="inspect-header">
          <h2>Inspect</h2>
          <button type="button" className="ghost" onClick={() => setInspectOpen(false)} aria-label="Close">
            ✕
          </button>
        </div>
        {!turns ? (
          <p>Loading...</p>
        ) : turns.length === 0 ? (
          <p>No messages yet.</p>
        ) : (
          // Newest message first; click one to show or hide what happened.
          <ol className="inspect-list">
            {turns.map((turn, i) => (
              <li key={i}>
                <button
                  type="button"
                  className={`inspect-item ${i === expanded ? "open" : ""}`}
                  onClick={() => setSelected(i === expanded ? -1 : i)}
                >
                  <span className="inspect-item-title">
                    #{i + 1} {turn.user}
                  </span>
                  <span>{turn.time}</span>
                </button>
                {i === expanded && <InspectTurn turn={turn} />}
              </li>
            )).reverse()}
          </ol>
        )}
      </aside>

      <main id="messages" ref={messagesRef} onScroll={onMessagesScroll}>
        {/* Welcome screen while the chat is empty: example prompts send right away. */}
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
                <button key={prompt} type="button" className="example" onClick={() => sendMessage(prompt)}>
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((message, i) => (
          <div key={i} className={`message ${message.role}`}>
            {/* Open while the model is still thinking; folds up once the answer starts. */}
            {message.reasoning && (
              <details className="reasoning" open={!message.text}>
                <summary>{message.text ? "Thought process" : "Thinking..."}</summary>
                {message.reasoning}
              </details>
            )}
            {/* The model's answers are Markdown; everything else is plain text. */}
            {message.role === "assistant" ? <Markdown text={message.text} /> : message.text}
          </div>
        ))}
        {/* Until the first piece of the reply arrives */}
        {loading && ["user", "tool"].includes(messages[messages.length - 1]?.role) && (
          <div className="message assistant thinking" aria-label="Thinking">
            <span />
            <span />
            <span />
          </div>
        )}
      </main>

      {/* Token counts, just above the chat box. ↓ is what the model wrote: it
          counts up while a reply streams and stays when it's done. The chat total
          (everything sent plus the reply) is shown next to it once known, since the
          model only reports it at the end. Click it (or /tokens) for the breakdown. */}
      <div id="status-line" ref={statusLineRef}>
        {/* Always on the page, so it can fade in and out; the "open" class shows it. */}
        <div className={`token-panel ${tokenPanelOpen ? "open" : ""}`}>
          {tokenPanel && (
            <>
              <div className="token-panel-title">
                <strong>Tokens in the latest model call</strong>
                {tokenPanel.total !== undefined && <span>{tokenPanel.total.toLocaleString()}</span>}
              </div>
              {tokenPanel.error ? (
                <p>Error: {tokenPanel.error}</p>
              ) : !tokenPanel.parts ? (
                <p>Counting...</p>
              ) : (
                <>
                  {/* One colored segment per part, as wide as its share of the total. */}
                  <div className="token-bar">
                    {tokenPanel.parts.map(
                      (part) =>
                        part.tokens > 0 && (
                          <span
                            key={part.label}
                            title={`${part.label}: ${part.tokens.toLocaleString()}`}
                            style={{ flexGrow: part.tokens, background: partColor(part.label) }}
                          />
                        ),
                    )}
                  </div>
                  <table>
                    <tbody>
                      {tokenPanel.parts.map((part) => (
                        <tr key={part.label}>
                          <td>
                            <span className="token-dot" style={{ background: partColor(part.label) }} />
                            {part.label}
                          </td>
                          <td className="number">{part.tokens.toLocaleString()}</td>
                          <td className="number share">
                            {Math.round((100 * part.tokens) / (tokenPanel.total || 1))}%
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
            </>
          )}
        </div>
        {loading ? (
          <span className="status-text">
            Working… ↓ {(replyTokens + streamedTokens).toLocaleString()} tokens
          </span>
        ) : (
          usage && (
            <button type="button" className="status-text" onClick={showTokens}>
              ↓ {replyTokens.toLocaleString()} tokens · {usage.total_tokens.toLocaleString()} in this chat
            </button>
          )
        )}
      </div>

      <form id="chat-form" onSubmit={send}>
        {modelList && (
          <ul className="command-suggestions" ref={modelPickerRef}>
            {modelList.models.map((name, i) => (
              <li key={name}>
                <button
                  type="button"
                  className={i === modelHighlighted ? "active" : ""}
                  onClick={() => chooseModel(name)}
                  onMouseEnter={() => setModelHighlighted(i)}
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
        {/* The chat box and the send button, in one card. */}
        <div className="composer">
          <textarea
            id="chat-input"
            ref={inputRef}
            rows={1}
            value={input}
            onChange={(event) => {
              setInput(event.target.value);
              setHighlighted(0);
            }}
            onKeyDown={onInputKeyDown}
            placeholder="Ask Forgeline anything..."
            autoComplete="off"
            autoFocus
          />
          {/* Not disabled while loading, so Enter still works for /inspect.
              send() ignores normal messages until the reply is done; "busy" only dims it. */}
          <button
            type="submit"
            className={`send-button ${loading || !input.trim() ? "busy" : ""}`}
            aria-label="Send"
          >
            <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
              <path d="M12 19V5M5 12l7-7 7 7" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </div>
        <p className="composer-hint">Enter to send · Shift+Enter for a new line · / for commands</p>
      </form>
    </>
  );
}
