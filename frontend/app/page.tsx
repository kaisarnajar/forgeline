"use client";

import { FormEvent, KeyboardEvent as ReactKeyboardEvent, useEffect, useRef, useState } from "react";
import InspectTurn, { Turn } from "./InspectTurn";
import Markdown from "./Markdown";

const EXAMPLE_PROMPTS = [
  "What files are in the workspace?",
  "Create a Python script that counts the words in a text file",
  "Write tests for a function that reverses a string",
  "Explain what an AI coding agent does",
];

type ChatMessage = {
  // plan = the task list; agents = the sub agents card; section = a step header like "Step 1 of 3: ..."
  role: "user" | "assistant" | "error" | "info" | "tool" | "plan" | "agents" | "section";
  text: string;
  reasoning?: string;
  summary?: string; // on a compaction note: replaces every message before it
  tasks?: Task[]; // on a plan or agents message
};

type Task = { text: string; status: "pending" | "running" | "done" | "failed" };

// Shows `backticks` in plan steps as inline code (they aren't rendered as Markdown).
function withInlineCode(text: string) {
  return text.split("`").map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part));
}

// A task list (the plan, or the sub agents): a spinner while running, ✓ or ✕ once done.
function PlanCard({ title, tasks }: { title: string; tasks: Task[] }) {
  const done = tasks.filter((task) => task.status === "done").length;
  return (
    <>
      <div className="plan-title">
        <strong>{title}</strong>
        <span>
          {done} of {tasks.length} done
        </span>
      </div>
      <ol className="plan-tasks">
        {tasks.map((task, i) => (
          <li key={i} className={`plan-task ${task.status}`}>
            <span className="plan-icon">{task.status === "done" ? "✓" : task.status === "failed" ? "✕" : ""}</span>
            <span>{withInlineCode(task.text)}</span>
          </li>
        ))}
      </ol>
    </>
  );
}

type ModelList = {
  current: string;
  models: string[];
};

type Usage = {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
};

// Small, so even a short scroll up stops the auto-scroll.
const AT_BOTTOM_PX = 16;

// Parts that also appear in Inspect use the same color there.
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

// {} while counting, then the /tokens answer or an error.
type TokenPanel = {
  parts?: { label: string; tokens: number }[];
  total?: number;
  error?: string;
  usage?: Usage; // the call these counts are for, to tell when they're stale
};

// Show only one argument (path/pattern/command/skill), never e.g. a whole file's content.
function describeTool(tool: { name: string; arguments: string }) {
  try {
    const args = JSON.parse(tool.arguments);
    const shown = args.path ?? args.pattern ?? args.command ?? args.skill ?? Object.values(args)[0];
    return `Used ${tool.name}: ${shown}`;
  } catch {
    return `Used ${tool.name}`;
  }
}

function errorText(error: unknown) {
  return `Error: ${error instanceof Error ? error.message : String(error)}`;
}

// Only user/assistant text is sent; the latest summary replaces everything before it.
// The summary wording must match the backend's auto_compact.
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
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID());
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [turns, setTurns] = useState<Turn[] | null>(null); // null = not loaded yet
  const [inspectOpen, setInspectOpen] = useState(false);
  // Expanded Inspect call: null = the newest one, -1 = none.
  const [selected, setSelected] = useState<number | null>(null);
  const [modelList, setModelList] = useState<ModelList | null>(null); // null = picker closed
  const [currentModel, setCurrentModel] = useState(""); // shown in the header; "" = unknown
  const [modelHighlighted, setModelHighlighted] = useState(0);
  const modelPickerRef = useRef<HTMLUListElement>(null);
  // Every call sends the whole chat, so the latest total is the chat's size.
  const [usage, setUsage] = useState<Usage | null>(null);
  // Reply tokens = exact count of finished steps + estimate of the streaming step (~1 per piece).
  const [replyTokens, setReplyTokens] = useState(0);
  const [streamedTokens, setStreamedTokens] = useState(0);
  // Kept after closing so the panel can fade out.
  const [tokenPanel, setTokenPanel] = useState<TokenPanel | null>(null);
  const [tokenPanelOpen, setTokenPanelOpen] = useState(false);
  const statusLineRef = useRef<HTMLDivElement>(null);
  const messagesRef = useRef<HTMLElement>(null);
  // A ref, not state: it changes on every scroll and nothing needs to re-render.
  const atBottomRef = useRef(true);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // Grow the chat box with its text (up to the CSS max-height).
  useEffect(() => {
    const box = inputRef.current;
    if (!box) return;
    box.style.height = "auto"; // reset first, so it can shrink
    box.style.height = `${box.scrollHeight}px`;
  }, [input]);

  // If the backend can't list models (e.g. not Ollama), the badge stays hidden.
  useEffect(() => {
    fetch("/models")
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => data && setCurrentModel(data.current))
      .catch(() => {});
  }, []);

  function addMessage(role: ChatMessage["role"], text: string) {
    setMessages((prev) => [...prev, { role, text }]);
  }

  async function openModelPicker() {
    const response = await fetch("/models");
    const data = await response.json();
    if (!response.ok) return addMessage("error", `Error: ${data.detail}`);
    setModelList(data);
    setCurrentModel(data.current);
    setModelHighlighted(Math.max(0, data.models.indexOf(data.current)));
    inputRef.current?.focus(); // the picker is driven by keys in the chat box
  }

  function closeModelPicker() {
    setModelList(null);
    inputRef.current?.focus();
  }

  // Loading a model can take seconds, so "loading" holds off new messages meanwhile.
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
      addMessage("error", errorText(error));
    } finally {
      setLoading(false);
    }
  }

  async function refreshInspect() {
    const response = await fetch(`/inspect?session_id=${sessionId}`);
    setTurns(await response.json());
  }

  function openInspect() {
    setInspectOpen(true);
    setSelected(null);
    refreshInspect();
  }

  const expanded = selected ?? (turns ? turns.length - 1 : -1);

  async function compactChat() {
    const history = toHistory(messages);
    if (history.length === 0) return addMessage("info", "Nothing to compact yet: send a message first.");

    setLoading(true);
    setTokenPanelOpen(false);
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
        setUsage({ prompt_tokens: data.tokens, completion_tokens: 0, total_tokens: data.tokens });
        setReplyTokens(0);
      }
    } catch (error) {
      replaceProgress({ role: "error", text: errorText(error) });
    } finally {
      setLoading(false);
    }
  }

  function clearChat() {
    if (loading) return;
    setSessionId(crypto.randomUUID());
    setMessages([]);
    setTurns([]);
    setUsage(null);
    setTokenPanelOpen(false);
    atBottomRef.current = true;
  }

  async function showTokens() {
    if (tokenPanelOpen) return setTokenPanelOpen(false);
    if (!usage) return addMessage("info", "No tokens yet: send a message first.");
    setTokenPanelOpen(true);
    if (tokenPanel?.parts && tokenPanel.usage === usage) return; // counted for this call already
    setTokenPanel({});
    const countedFor = usage;
    const response = await fetch(`/tokens?session_id=${sessionId}`);
    const data = await response.json();
    // Errors carry no usage, so the next open tries again.
    setTokenPanel(response.ok ? { ...data, usage: countedFor } : { error: data.detail });
  }

  // Handled here, never sent to the model.
  const commands = [
    { name: "/inspect", description: "Show what was sent to the model and what it returned", run: openInspect },
    { name: "/clear", description: "Clear the chat and start fresh", run: clearChat, disabled: loading },
    { name: "/model", description: "Choose which Ollama model to use", run: openModelPicker, disabled: loading },
    { name: "/tokens", description: "Show where the chat's tokens go", run: showTokens },
    { name: "/compact", description: "Summarize the chat now to free up space", run: compactChat, disabled: loading },
    { name: "/plan", description: "Plan a big task, then do it step by step", run: () => setInput("/plan ") },
  ];

  const suggestions =
    input.startsWith("/") && !input.includes(" ")
      ? commands.filter((command) => command.name.startsWith(input))
      : [];
  const [highlighted, setHighlighted] = useState(0);

  function runCommand(command: (typeof commands)[number]) {
    if (command.disabled) return; // keep the text
    setInput("");
    command.run();
  }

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
      // isComposing: Enter that confirms an input-method word (e.g. Japanese) shouldn't send.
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

  // A last refresh when streaming ends picks up the final chunk (token usage).
  useEffect(() => {
    if (!inspectOpen || !loading) return;
    const timer = setInterval(refreshInspect, 500);
    return () => {
      clearInterval(timer);
      refreshInspect();
    };
  }, [inspectOpen, loading]);

  function appendToReply(kind: "text" | "reasoning", piece: string) {
    setMessages((prev) => {
      const last = prev[prev.length - 1];
      const reply = last?.role === "assistant" ? last : { role: "assistant" as const, text: "" };
      const updated = { ...reply, [kind]: (reply[kind] ?? "") + piece };
      return last === reply ? [...prev.slice(0, -1), updated] : [...prev, updated];
    });
  }

  // Close on Escape or an outside click; the token count toggles the panel itself.
  useEffect(() => {
    if (!tokenPanelOpen) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setTokenPanelOpen(false);
    }
    function onPointerDown(event: PointerEvent) {
      // The status line is full width, so its empty rest counts as outside.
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

  useEffect(() => {
    if (!inspectOpen) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setInspectOpen(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [inspectOpen]);

  // Auto-scroll only while the user is at the bottom, so scrolling up to read isn't interrupted.
  useEffect(() => {
    const list = messagesRef.current;
    if (list && atBottomRef.current) list.scrollTop = list.scrollHeight;
  }, [messages, loading]);

  function onMessagesScroll() {
    const list = messagesRef.current;
    if (!list) return;
    atBottomRef.current = list.scrollHeight - list.scrollTop - list.clientHeight < AT_BOTTOM_PX;
  }

  // Update one task's status in the latest plan (or sub agents) card.
  function setTaskStatus(role: "plan" | "agents", index: number, status: Task["status"]) {
    setMessages((prev) => {
      const at = prev.findLastIndex((m) => m.role === role);
      const tasks = prev[at].tasks!.map((task, i) => (i === index ? { ...task, status } : task));
      return prev.map((m, i) => (i === at ? { ...m, tasks } : m));
    });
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
    // "/plan <task>" plans the task first, then does it step by step.
    if (text.startsWith("/plan ")) sendMessage(text.slice(6).trim(), true);
    else sendMessage(text);
  }

  async function sendMessage(text: string, plan = false) {
    setLoading(true);
    setStreamedTokens(0);
    setReplyTokens(0);
    setTokenPanelOpen(false);
    atBottomRef.current = true;
    setMessages((prev) => [...prev, { role: "user", text }]);

    try {
      const response = await fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: toHistory([...messages, { role: "user", text }]),
          session_id: sessionId,
          plan,
        }),
      });
      if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`);

      // SSE: "data: {json}" blocks separated by a blank line.
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const events = buffer.split("\n\n");
        buffer = events.pop() ?? ""; // may be incomplete
        for (const event of events) {
          const data = JSON.parse(event.replace(/^data: /, ""));
          if (data.error) throw new Error(data.error);
          if (data.plan) {
            const tasks = data.plan.map((text: string) => ({ text, status: "pending" }));
            setMessages((prev) => [...prev, { role: "plan", text: "", tasks }]);
          }
          if (data.task) setTaskStatus("plan", data.task.index, data.task.status);
          if (data.agents) {
            const tasks = data.agents.map((text: string) => ({ text, status: "pending" }));
            setMessages((prev) => [...prev, { role: "agents", text: "", tasks }]);
          }
          if (data.agent) setTaskStatus("agents", data.agent.index, data.agent.status);
          if (data.section) addMessage("section", data.section);
          // run_subagents shows as the Sub agents card instead.
          if (data.tool && data.tool.name !== "run_subagents") addMessage("tool", describeTool(data.tool));
          if (data.reasoning) appendToReply("reasoning", data.reasoning);
          if (data.text) appendToReply("text", data.text);
          if (data.reasoning || data.text) setStreamedTokens((n) => n + 1);
          if (data.usage) {
            // Step ended: exact count replaces the estimate (tool calls arrive in one piece).
            setUsage(data.usage);
            setReplyTokens((n) => n + data.usage.completion_tokens);
            setStreamedTokens(0);
          }
          if (data.summary) {
            // Auto-compact ran: the summary note goes before the message just sent.
            const note = "The chat got long, so the earlier messages were summarized to save space.";
            setMessages((prev) => {
              const sent = prev.findLastIndex((m) => m.role === "user");
              return [...prev.slice(0, sent), { role: "info", text: note, summary: data.summary }, ...prev.slice(sent)];
            });
          }
        }
      }
    } catch (error) {
      addMessage("error", errorText(error));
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

      <div
        className={`inspect-backdrop ${inspectOpen ? "open" : ""}`}
        onClick={() => setInspectOpen(false)}
      />

      {/* Always rendered so it can slide out. */}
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
            {message.reasoning && (
              <details className="reasoning" open={!message.text}>
                <summary>{message.text ? "Thought process" : "Thinking..."}</summary>
                {message.reasoning}
              </details>
            )}
            {message.role === "assistant" ? (
              <Markdown text={message.text} />
            ) : message.tasks ? (
              <PlanCard title={message.role === "agents" ? "Sub agents" : "Plan"} tasks={message.tasks} />
            ) : message.role === "section" ? (
              <span>{withInlineCode(message.text)}</span>
            ) : (
              message.text
            )}
          </div>
        ))}
        {loading && ["user", "tool", "plan", "agents", "section"].includes(messages[messages.length - 1]?.role) && (
          <div className="message assistant thinking" aria-label="Thinking">
            <span />
            <span />
            <span />
          </div>
        )}
      </main>

      <div id="status-line" ref={statusLineRef}>
        {/* Always rendered so it can fade out. */}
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
          {/* Never disabled, so Enter still works for /inspect during a reply; "busy" only dims it. */}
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
