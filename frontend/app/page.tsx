"use client";

// The chat page: holds the chat's state and wires the pieces together. The pieces:
//   Sidebar (saved chats), Header, MessageList, StatusLine (token count), InspectPanel, PickList (pop-up lists)
//   api.ts (talking to the backend), hooks.ts (dismiss and auto-scroll), types.ts

import { FormEvent, KeyboardEvent, useEffect, useRef, useState } from "react";
import { deleteChat, describeTool, errorText, listChats, loadChat, pinChat, postJson, saveChat, streamChat, toHistory } from "./api";
import ConfirmDialog from "./ConfirmDialog";
import Header from "./Header";
import { useAutoScroll, useDismiss } from "./hooks";
import InspectPanel from "./InspectPanel";
import { Selection, Turn } from "./Inspector";
import MessageList from "./MessageList";
import PickList from "./PickList";
import Sidebar from "./Sidebar";
import StatusLine from "./StatusLine";
import { suggestNext } from "./suggest";
import { ChatMessage, ChatSummary, Job, ModelList, Task, TokenBreakdown, Usage } from "./types";

export default function ChatPage() {
  // The chat
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID());
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false); // a reply (or a model switch, or /compact) is running
  const [replying, setReplying] = useState(false); // a /chat reply is running, so Stop is shown
  const replyAbort = useRef<AbortController | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const scroll = useAutoScroll<HTMLElement>([messages, loading]);

  // Saved chats in the sidebar. The current chat is saved after each reply (when it's "unsaved").
  const [chats, setChats] = useState<ChatSummary[]>([]);
  const unsaved = useRef(false);
  const [toDelete, setToDelete] = useState<ChatSummary | null>(null); // asking "Delete this chat?"

  // Background jobs: finished reports wait here until the main agent is free.
  const [inbox, setInbox] = useState<{ job: number; report: string }[]>([]);
  const messagesRef = useRef(messages); // the latest messages, for checkJobs' timer
  messagesRef.current = messages;

  // Tokens: every call sends the whole chat, so the latest total is the chat's size.
  const [usage, setUsage] = useState<Usage | null>(null);
  const [replyTokens, setReplyTokens] = useState(0); // exact count of the reply's finished steps
  const [streamedTokens, setStreamedTokens] = useState(0); // estimate for the streaming step
  const [breakdown, setBreakdown] = useState<TokenBreakdown | null>(null);
  const [breakdownOpen, setBreakdownOpen] = useState(false);

  // Inspect
  const [inspectOpen, setInspectOpen] = useState(false);
  const [turns, setTurns] = useState<Turn[] | null>(null); // null = not loaded yet
  const [selected, setSelected] = useState<Selection | null>(null); // null = follow the newest call

  // Models
  const [currentModel, setCurrentModel] = useState(""); // shown in the header; "" = unknown
  const [modelList, setModelList] = useState<ModelList | null>(null); // null = picker closed
  const [modelHighlighted, setModelHighlighted] = useState(0);
  const modelPickerRef = useRef<HTMLUListElement>(null);

  function addMessage(role: ChatMessage["role"], text: string) {
    setMessages((prev) => [...prev, { role, text }]);
  }

  // ---- Sending a message ----

  async function send(event: FormEvent) {
    event.preventDefault();
    const text = input.trim();
    const command = commands.find((c) => c.name === text);
    if (command) return runCommand(command);
    if (!text || loading) return;
    setInput("");
    // "/plan <task>" plans the task first, then does it step by step.
    if (text.startsWith("/plan ")) sendMessage(text.slice(6).trim(), true);
    else sendMessage(text);
  }

  // notification: text is a finished job's report, sent so the main agent can act on it.
  async function sendMessage(text: string, plan = false, notification = false) {
    const sent: ChatMessage = { role: notification ? "notification" : "user", text };
    unsaved.current = true;
    setLoading(true);
    setStreamedTokens(0);
    setReplyTokens(0);
    setBreakdownOpen(false);
    scroll.followAgain();
    setMessages((prev) => [...prev, sent]);
    const abort = new AbortController();
    replyAbort.current = abort;
    setReplying(true);
    try {
      const history = toHistory([...messages, sent]);
      await streamChat({ messages: history, session_id: sessionId, plan, notification }, handleEvent, abort.signal);
    } catch (error) {
      if (abort.signal.aborted) {
        // The steps still spinning won't hear back, so mark them stopped (job cards update from /jobs).
        const stopped = (tasks: Task[]) => tasks.map((t) => (t.status === "running" ? { ...t, status: "failed" as const } : t));
        setMessages((prev) => [
          ...prev.map((m) => (m.tasks && !m.job ? { ...m, tasks: stopped(m.tasks) } : m)),
          { role: "info", text: "Stopped." },
        ]);
      } else addMessage("error", errorText(error));
    } finally {
      replyAbort.current = null;
      setReplying(false);
      setLoading(false);
    }
  }

  // The Stop button: the backend ends the reply (the model's writing, its tools, its sub
  // agents); the browser stops listening right away rather than wait for that.
  function stopReply() {
    postJson("/stop", { session_id: sessionId }).catch(() => {});
    replyAbort.current?.abort();
  }

  // One event from /chat.
  function handleEvent(data: any) {
    if (data.error) throw new Error(data.error);
    if (data.plan) addTaskCard("plan", data.plan);
    if (data.task) setTaskStatus("plan", data.task.index, data.task.status);
    if (data.agents) addTaskCard("agents", data.agents, data.job);
    if (data.agent) setTaskStatus("agents", data.agent.index, data.agent.status);
    if (data.nag)
      addMessage(
        "info",
        data.nag.level === "soft"
          ? `Reminder sent to the model: ${data.nag.calls} tool calls used so far.`
          : `Stopped the model after ${data.nag.calls} tool calls; asking it to sum up.`,
      );
    if (data.section) addMessage("section", data.section);
    // run_subagents shows as the Sub agents card instead.
    if (data.tool && data.tool.name !== "run_subagents") addMessage("tool", describeTool(data.tool));
    if (data.report) addMessage("info", data.report); // a teammate's report: [name] ✓ …
    if (data.reasoning) appendToReply("reasoning", data.reasoning);
    if (data.text) appendToReply("text", data.text);
    if (data.reasoning || data.text) setStreamedTokens((n) => n + 1);
    if (data.usage) {
      // A step ended: its exact count replaces the estimate (tool calls arrive in one piece).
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

  // Add a streamed piece to the reply, starting the reply if needed.
  function appendToReply(kind: "text" | "reasoning", piece: string) {
    setMessages((prev) => {
      const last = prev[prev.length - 1];
      const reply = last?.role === "assistant" ? last : { role: "assistant" as const, text: "" };
      const updated = { ...reply, [kind]: (reply[kind] ?? "") + piece };
      return last === reply ? [...prev.slice(0, -1), updated] : [...prev, updated];
    });
  }

  // A plan or sub agents card, with every task pending (running, for a background job).
  function addTaskCard(role: "plan" | "agents", texts: string[], job?: number) {
    const tasks: Task[] = texts.map((text) => ({ text, status: job ? "running" : "pending" }));
    setMessages((prev) => [...prev, { role, text: "", tasks, job }]);
  }

  // Update the background jobs' cards, and queue the reports of jobs that just finished.
  async function checkJobs() {
    const response = await fetch(`/jobs?session_id=${sessionId}`);
    if (!response.ok) return;
    const jobs: Job[] = await response.json();
    setMessages((prev) =>
      prev.map((m) => {
        const job = jobs.find((j) => j.id === m.job);
        return job ? { ...m, tasks: m.tasks!.map((task, i) => ({ ...task, status: job.status[i] })) } : m;
      }),
    );
    const undelivered = (id: number) => messagesRef.current.some((m) => m.job === id && !m.delivered);
    setInbox((prev) => [
      ...prev,
      ...jobs
        .filter((job) => job.done && undelivered(job.id) && !prev.some((item) => item.job === job.id))
        .map((job) => ({ job: job.id, report: job.report! })),
    ]);
  }

  // Update one task's status in the latest plan (or sub agents) card.
  function setTaskStatus(role: "plan" | "agents", index: number, status: Task["status"]) {
    setMessages((prev) => {
      const at = prev.findLastIndex((m) => m.role === role);
      const tasks = prev[at].tasks!.map((task, i) => (i === index ? { ...task, status } : task));
      return prev.map((m, i) => (i === at ? { ...m, tasks } : m));
    });
  }

  // ---- Commands ----

  function clearChat() {
    if (!loading) showChat(crypto.randomUUID(), []);
  }

  // ---- Saved chats ----

  async function refreshChats() {
    setChats(await listChats());
  }

  async function openChat(id: string) {
    if (loading || id === sessionId) return;
    try {
      showChat(id, await loadChat(id));
    } catch (error) {
      addMessage("error", errorText(error));
    }
  }

  async function togglePin(chat: ChatSummary) {
    await pinChat(chat.id, !chat.pinned);
    refreshChats();
  }

  // Called once the delete dialog is confirmed.
  async function removeChat(chat: ChatSummary) {
    setToDelete(null);
    await deleteChat(chat.id);
    if (chat.id === sessionId) showChat(crypto.randomUUID(), []);
    refreshChats();
  }

  // Switch to a chat (its session id is also its id in the sidebar and in Inspect).
  function showChat(id: string, saved: ChatMessage[]) {
    setSessionId(id);
    setMessages(saved);
    setInbox([]); // undelivered reports are picked up again from /jobs when we come back
    setTurns([]);
    setSelected(null);
    setUsage(null);
    setBreakdownOpen(false);
    scroll.followAgain();
  }

  async function compactChat() {
    const history = toHistory(messages);
    if (history.length === 0) return addMessage("info", "Nothing to compact yet: send a message first.");
    unsaved.current = true;

    setLoading(true);
    setBreakdownOpen(false);
    // Shown while compacting, then replaced by the result (or an error).
    const progress: ChatMessage = { role: "info", text: "Compacting the chat..." };
    const replaceProgress = (result: ChatMessage) =>
      setMessages((prev) => [...prev.filter((m) => m !== progress), result]);
    setMessages((prev) => [...prev, progress]);
    try {
      const data = await postJson("/compact", { messages: history, session_id: sessionId });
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

  // Open or close the token breakdown. It's counted once per model call and kept until the next.
  async function toggleBreakdown() {
    if (breakdownOpen) return setBreakdownOpen(false);
    if (!usage) return addMessage("info", "No tokens yet: send a message first.");
    setBreakdownOpen(true);
    if (breakdown?.parts && breakdown.usage === usage) return; // counted for this call already
    setBreakdown({});
    const countedFor = usage;
    const response = await fetch(`/tokens?session_id=${sessionId}`);
    const data = await response.json();
    // Errors carry no usage, so the next open tries again.
    setBreakdown(response.ok ? { ...data, usage: countedFor } : { error: data.detail });
  }

  function openInspect() {
    setInspectOpen(true);
    setSelected(null);
    refreshInspect();
  }

  async function refreshInspect() {
    const response = await fetch(`/inspect?session_id=${sessionId}`);
    setTurns(await response.json());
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
      const data = await postJson("/model", { name });
      addMessage("info", `Now using ${data.current}`);
      setCurrentModel(data.current);
    } catch (error) {
      addMessage("error", errorText(error));
    } finally {
      setLoading(false);
    }
  }

  async function showWorktrees() {
    const response = await fetch("/worktrees");
    const data = await response.json();
    if (!response.ok) return addMessage("error", data.detail ?? "Could not list worktrees.");
    addMessage("listing", data.text);
  }

  // Slash commands: handled here, never sent to the model.
  const commands = [
    { name: "/inspect", description: "Show what was sent to the model and what it returned", run: openInspect },
    { name: "/clear", description: "Clear the chat and start fresh", run: clearChat, disabled: loading },
    { name: "/model", description: "Choose which Ollama model to use", run: openModelPicker, disabled: loading },
    { name: "/tokens", description: "Show where the chat's tokens go", run: toggleBreakdown },
    { name: "/compact", description: "Summarize the chat now to free up space", run: compactChat, disabled: loading },
    { name: "/plan", description: "Plan a big task, then do it step by step", run: () => setInput("/plan ") },
    { name: "/worktrees", description: "List the git worktrees in the workspace", run: showWorktrees },
  ];
  type Command = (typeof commands)[number];

  // Next-prompt suggestions from what the user asked so far; shown while the chat box is empty.
  const nextPrompts =
    loading || input ? [] : suggestNext(messages.filter((m) => m.role === "user").map((m) => m.text));

  // While typing "/..." (no space yet), suggest the matching commands.
  const suggestions = input.startsWith("/") && !input.includes(" ") ? commands.filter((c) => c.name.startsWith(input)) : [];
  const [highlighted, setHighlighted] = useState(0);

  function runCommand(command: Command) {
    if (command.disabled) return; // keep the text
    setInput("");
    command.run();
  }

  // ---- Keyboard ----

  // Arrow keys move through the open list and Enter picks; otherwise Enter sends, Shift+Enter is a new line.
  function onInputKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (modelList && modelList.models.length > 0) {
      const count = modelList.models.length;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        setModelHighlighted((modelHighlighted + (event.key === "ArrowDown" ? 1 : -1) + count) % count);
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
      const count = suggestions.length;
      setHighlighted((highlighted + (event.key === "ArrowDown" ? 1 : -1) + count) % count);
    } else if (event.key === "Tab") {
      event.preventDefault();
      setInput(current.name);
    } else if (event.key === "Enter") {
      event.preventDefault();
      runCommand(current);
    }
  }

  // ---- Effects ----

  // Grow the chat box with its text (up to the CSS max-height).
  useEffect(() => {
    const box = inputRef.current;
    if (!box) return;
    box.style.height = "auto"; // reset first, so it can shrink
    box.style.height = `${box.scrollHeight}px`;
  }, [input]);

  // Show the current model in the header. If the backend can't list models (e.g. not Ollama), it stays hidden.
  useEffect(() => {
    fetch("/models")
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => data && setCurrentModel(data.current))
      .catch(() => {});
  }, []);

  // While Inspect is open and a reply streams, refresh it twice a second; once more at the end.
  useEffect(() => {
    if (!inspectOpen || !loading) return;
    const timer = setInterval(refreshInspect, 500);
    return () => {
      clearInterval(timer);
      refreshInspect();
    };
  }, [inspectOpen, loading]);

  // Until every background job's report is delivered, check on them every 2 seconds.
  const jobsPending = messages.some((m) => m.job && !m.delivered);
  useEffect(() => {
    if (!jobsPending) return;
    const timer = setInterval(checkJobs, 2000);
    return () => clearInterval(timer);
  }, [jobsPending, sessionId]);

  // Deliver finished jobs' reports one at a time, only between replies: never mid-reply.
  useEffect(() => {
    if (loading || inbox.length === 0) return;
    const [next, ...rest] = inbox;
    setInbox(rest);
    setMessages((prev) => prev.map((m) => (m.job === next.job ? { ...m, delivered: true } : m)));
    sendMessage(next.report, false, true);
  }, [inbox, loading]);

  // List the saved chats once at the start.
  useEffect(() => {
    refreshChats();
  }, []);

  // Save the chat once a reply (or /compact) has finished, then refresh the list's order.
  useEffect(() => {
    if (loading || !unsaved.current) return;
    unsaved.current = false;
    saveChat(sessionId, messages).then(refreshChats);
  }, [loading, messages]);

  useDismiss(inspectOpen, () => setInspectOpen(false)); // the backdrop handles outside clicks
  useDismiss(modelList !== null, closeModelPicker, (target) => modelPickerRef.current?.contains(target) ?? false);

  // ---- Page ----

  return (
    <div className="app">
      <Sidebar
        chats={chats}
        activeId={sessionId}
        disabled={loading}
        onNew={clearChat}
        onOpen={openChat}
        onPin={togglePin}
        onDelete={setToDelete}
      />
      <ConfirmDialog
        open={toDelete !== null}
        title="Delete chat?"
        message={`"${toDelete?.title ?? ""}" will be deleted. This can't be undone.`}
        confirmLabel="Delete"
        danger
        onConfirm={() => toDelete && removeChat(toDelete)}
        onCancel={() => setToDelete(null)}
      />
      <div className="chat-area">
      <Header
        model={currentModel}
        loading={loading}
        onModelClick={openModelPicker}
        onNewChat={clearChat}
        onInspect={openInspect}
      />

      <InspectPanel
        open={inspectOpen}
        turns={turns}
        selected={selected}
        onSelect={setSelected}
        onClose={() => setInspectOpen(false)}
      />

      <MessageList
        messages={messages}
        loading={loading}
        onExample={(prompt) => sendMessage(prompt)}
        listRef={scroll.ref}
        onScroll={scroll.onScroll}
      />

      <StatusLine
        loading={loading}
        usage={usage}
        replyTokens={replyTokens}
        streamedTokens={streamedTokens}
        breakdown={breakdown}
        open={breakdownOpen}
        onToggle={toggleBreakdown}
        onClose={() => setBreakdownOpen(false)}
      />

      <form id="chat-form" onSubmit={send}>
        {modelList && (
          <PickList
            items={modelList.models}
            highlighted={modelHighlighted}
            onPick={chooseModel}
            onHighlight={setModelHighlighted}
            listRef={modelPickerRef}
            label={(name) => (
              <>
                {name === modelList.current ? "● " : "○ "}
                {name}
                {name === modelList.current && " (current)"}
              </>
            )}
          />
        )}
        {suggestions.length > 0 && (
          <PickList
            items={suggestions}
            highlighted={highlighted}
            onPick={runCommand}
            onHighlight={setHighlighted}
            label={(command) => (
              <>
                <strong>{command.name}</strong> <span className="command-description">{command.description}</span>
              </>
            )}
          />
        )}
        {nextPrompts.length > 0 && (
          <div className="next-prompts">
            <span>Try next:</span>
            {nextPrompts.map((prompt) => (
              <button key={prompt} type="button" onClick={() => sendMessage(prompt)}>
                {prompt}
              </button>
            ))}
          </div>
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
          {replying ? (
            // Enter still submits the form during a reply, so commands like /inspect keep working.
            <button type="button" className="send-button stop-button" onClick={stopReply} aria-label="Stop" title="Stop">
              <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
                <rect x="5" y="5" width="14" height="14" rx="2.5" fill="currentColor" />
              </svg>
            </button>
          ) : (
            // Never disabled, so Enter still works for /inspect while e.g. /compact runs; "busy" only dims it.
            <button type="submit" className={`send-button ${loading || !input.trim() ? "busy" : ""}`} aria-label="Send">
              <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                <path
                  d="M12 19V5M5 12l7-7 7 7"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>
          )}
        </div>
        <p className="composer-hint">Enter to send · Shift+Enter for a new line · / for commands</p>
      </form>
      </div>
    </div>
  );
}
