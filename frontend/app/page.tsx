"use client";

import { FormEvent, KeyboardEvent, useEffect, useRef, useState } from "react";
import ApprovalCards from "./ApprovalCards";
import { deleteChat, describeHook, discardDocument, describeMemory, describeTool, errorText, listChats, loadChat, pinChat, postJson, saveChat, streamChat, toHistory, uploadDocument } from "./api";
import ConfirmDialog from "./ConfirmDialog";
import { useDictation } from "./dictation";
import { attachTitle, DOCUMENT_TYPES, DocumentChip } from "./documents";
import Header, { PanelName } from "./Header";
import { useAutoScroll, useDismiss } from "./hooks";
import InspectPanel from "./InspectPanel";
import DocumentsPanel from "./DocumentsPanel";
import FeedbackPanel from "./FeedbackPanel";
import MemoryPanel from "./MemoryPanel";
import SettingsPanel, { SettingsData } from "./SettingsPanel";
import { Selection, Turn } from "./Inspector";
import MessageList from "./MessageList";
import PickList from "./PickList";
import Sidebar from "./Sidebar";
import Icon from "./Icon";
import StatusLine from "./StatusLine";
import Panel from "./Panel";
import { followSystemTheme } from "./theme";
import Toasts, { useToasts } from "./Toasts";
import { MAX_IMAGES, shrinkImage } from "./images";
import { Approval, AttachedDocument, ChatMessage, ChatSummary, Citations, Job, ModelList, Task, TokenBreakdown, Usage } from "./types";

const SHORTCUTS = [
  ["Enter", "Send the message"],
  ["Shift + Enter", "New line"],
  ["Tab", "Use the suggested prompt, or complete a command"],
  ["Ctrl/⌘ + K", "Show the commands"],
  ["Esc", "Stop the reply, or close a list or panel"],
  ["?", "Show these shortcuts"],
];

const OPEN_CHAT_KEY = "forgeline.openChat"; // localStorage: the open chat's id, so a reload reopens it

const NOTHING_ATTACHED: { images: string[]; documents: AttachedDocument[] } = { images: [], documents: [] };

export default function ChatPage() {
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID());
  const [memoryPending, setMemoryPending] = useState<{ session: string; turn: number; since: number } | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInputText] = useState("");
  const [loading, setLoading] = useState(false); // a reply (or a model switch, or /compact) is running
  const [replying, setReplying] = useState(false); // a /chat reply is running, so Stop is shown
  const [nextPrompt, setNextPrompt] = useState(""); // the model's guess at the next message; Tab uses it
  const suggestFor = useRef(""); // the chat a suggestion is wanted for; "" = none
  const moves = useRef(0); // counts sends and chat switches, to drop a late suggestion
  const replyAbort = useRef<AbortController | null>(null);
  const replyTurn = useRef<number | null>(null); // the running reply's Inspect turn, for its rating
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const scroll = useAutoScroll<HTMLElement>([messages, loading]);

  // The current chat is saved after each reply (when it's "unsaved").
  const [chats, setChats] = useState<ChatSummary[]>([]);
  const unsaved = useRef(false);
  const [toDelete, setToDelete] = useState<ChatSummary | null>(null);
  const [forgetToo, setForgetToo] = useState(false); // the delete dialog's "Also forget" box
  const [deleteAllOpen, setDeleteAllOpen] = useState(false);

  // Finished job reports wait here until the main agent is free.
  const [inbox, setInbox] = useState<{ job: number; report: string }[]>([]);
  const messagesRef = useRef(messages); // the latest messages, for checkJobs' timer
  messagesRef.current = messages;

  // Every call sends the whole chat, so the latest total is the chat's size.
  const [usage, setUsage] = useState<Usage | null>(null);
  const [replyTokens, setReplyTokens] = useState(0); // exact count of the reply's finished steps
  const [streamedTokens, setStreamedTokens] = useState(0); // estimate for the streaming step
  const [breakdown, setBreakdown] = useState<TokenBreakdown | null>(null);
  const [breakdownOpen, setBreakdownOpen] = useState(false);

  const [inspectOpen, setInspectOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [documentsOpen, setDocumentsOpen] = useState(false);
  const [feedbackOpen, setFeedbackOpen] = useState(false);
  const { toasts, show: toast } = useToasts();
  const [inspectError, setInspectError] = useState("");
  const [serverDown, setServerDown] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false); // the sidebar, on narrow screens
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [memoryVersion, setMemoryVersion] = useState(0); // goes up when a reply changed memory
  const [turns, setTurns] = useState<Turn[] | null>(null); // null = not loaded yet
  const [selected, setSelected] = useState<Selection | null>(null); // null = follow the newest call

  const [currentModel, setCurrentModel] = useState(""); // "" = unknown
  const [modelList, setModelList] = useState<ModelList | null>(null); // null = picker closed
  const [modelHighlighted, setModelHighlighted] = useState(0);
  const modelPickerRef = useRef<HTMLUListElement>(null);

  const [approvalMode, setApprovalMode] = useState(true); // ask before tools that change things
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [researchMode, setResearchMode] = useState(false); // every message starts a research run
  const [incognito, setIncognito] = useState(false); // nothing is recalled from memory or saved to it
  const [attachments, setAttachments] = useState<string[]>([]); // images for the next message, as data URLs
  const [canSeeImages, setCanSeeImages] = useState(false); // some model here can read images
  const [canAttachDocuments, setCanAttachDocuments] = useState(false); // document search is on in Settings
  const [documentChips, setDocumentChips] = useState<DocumentChip[]>([]); // documents attached since the last message
  const [canDictate, setCanDictate] = useState(false); // a Deepgram key is set in Settings
  const dictation = useDictation(setInputText, (text) => toast(text, "error"));
  const fileInput = useRef<HTMLInputElement>(null);
  const answered = useRef(new Set<number>()); // so a poll in flight doesn't bring a card back

  // Every change except dictation's own; it turns the microphone off, so new words can't overwrite an edit.
  function setInput(text: string) {
    dictation.cancel();
    setInputText(text);
  }

  function toggleDictation() {
    if (dictation.listening) dictation.stop();
    else dictation.start(input);
    inputRef.current?.focus(); // so Enter sends
  }

  function addMessage(role: ChatMessage["role"], text: string) {
    setMessages((prev) => [...prev, { role, text }]);
  }

  // The answer's sources, so [n] in it can be clicked. Saved with the chat.
  function attachToReply(citations: Citations) {
    setMessages((prev) => {
      const index = prev.findLastIndex((message) => message.role === "assistant");
      if (index < 0) return prev;
      const updated = [...prev];
      updated[index] = { ...updated[index], citations };
      return updated;
    });
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const text = input.trim();
    const documents = documentChips.flatMap((chip) => (chip.status === "ready" ? [{ name: chip.name, path: chip.path ?? "", pendingId: chip.pendingId }] : []));
    const attached = { images: attachments, documents };
    const command = attachments.length || documents.length ? undefined : commands.find((c) => c.name === text);
    if (command) return runCommand(command);
    if ((!text && !attachments.length && !documents.length) || loading) return;
    setInput("");
    setAttachments([]);
    setDocumentChips((prev) => prev.filter((chip) => chip.status === "saving…"));
    // "/plan <task>" plans the task first, then does it step by step.
    if (text.startsWith("/plan ")) sendMessage(text.slice(6).trim(), true, false, false, attached);
    else if (text.startsWith("/research ")) sendMessage(text.slice(10).trim(), false, false, true, attached);
    else if (text.startsWith("/ask ")) sendMessage(text.slice(5).trim(), false, false, false, attached, true);
    else sendMessage(text, false, false, researchMode, attached);
  }

  // notification: text is a finished job's report, sent so the main agent can act on it.
  async function sendMessage(text: string, plan = false, notification = false, research = false, attached = NOTHING_ATTACHED, ask = false) {
    const { images, documents } = attached;
    const sent: ChatMessage = {
      role: notification ? "notification" : "user",
      text,
      ...(images.length ? { images } : {}),
      ...(documents.length ? { documents } : {}),
    };
    unsaved.current = true;
    setLoading(true);
    setStreamedTokens(0);
    setReplyTokens(0);
    setBreakdownOpen(false);
    scroll.followAgain();
    setMessages((prev) => [...prev, sent]);
    setNextPrompt("");
    suggestFor.current = "";
    moves.current++;
    replyTurn.current = null;
    const abort = new AbortController();
    replyAbort.current = abort;
    setReplying(true);
    try {
      const history = toHistory([...messages, sent]);
      const pending_documents = documents.flatMap((document) => (document.pendingId ? [document.pendingId] : []));
      await streamChat(
        { messages: history, session_id: sessionId, plan, research, ask, notification, approval: approvalMode, incognito, pending_documents },
        handleEvent,
        abort.signal,
      );
      suggestFor.current = sessionId;
    } catch (error) {
      if (abort.signal.aborted) {
        // Spinning steps won't hear back, so mark them stopped (job cards update from /jobs).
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

  // The held files got past the hooks and now have their documents/ paths.
  function setSentDocuments(sent: AttachedDocument[]) {
    setMessages((prev) =>
      prev.map((m, i) =>
        i === lastSent(prev) ? { ...m, documents: [...(m.documents ?? []).filter((d) => !d.pendingId), ...sent] } : m,
      ),
    );
  }

  // The backend ends the reply; the browser stops listening right away rather than wait.
  function stopReply() {
    postJson("/stop", { session_id: sessionId }).catch((error) =>
      toast(`The server may still be working on that reply. ${errorText(error)}`, "error"),
    );
    replyAbort.current?.abort();
  }

  function handleEvent(data: any) {
    if (data.turn) replyTurn.current = data.turn; // sent first, so the reply's card can point at it
    if (data.documents) setSentDocuments(data.documents);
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
    if (data.note) addMessage("info", data.note);
    if (data.memory_turn) setMemoryPending({ session: sessionId, turn: data.memory_turn, since: Date.now() });
    if (data.retry) addMessage("info", `Model call failed (${data.retry.reason}); trying again in ${data.retry.wait} s…`);
    if (data.citations) attachToReply(data.citations);
    if (data.cache) addMessage("info", `Answer from cache (earlier question: "${data.cache.question}").`);
    // run_subagents shows as the Sub agents card instead.
    if (data.tool && data.tool.name !== "run_subagents") addMessage("tool", describeTool(data.tool));
    if (data.report) addMessage("info", data.report); // a teammate's report: [name] ✓ …
    // A hook's ordinary output is only in Inspect; the chat shows the ones that blocked or failed.
    if (data.hook && data.hook.status !== "output")
      addMessage(data.hook.status === "failed" ? "error" : "info", describeHook(data.hook));
    if (data.hook?.event === "UserPromptSubmit" && data.hook.status === "blocked") {
      setMessages((prev) => prev.map((m, i) => (i === lastSent(prev) ? { ...m, blocked: true } : m)));
    }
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
      // Auto-compact ran: the summary note goes before the turns it kept, so toHistory sends those after it.
      const note = "The chat got long, so the earlier messages were summarized to save space.";
      setMessages((prev) => {
        const at = keptStart(prev, lastSent(prev), data.kept ?? 0);
        return [...prev.slice(0, at), { role: "info", text: note, summary: data.summary }, ...prev.slice(at)];
      });
    }
  }

  function appendToReply(kind: "text" | "reasoning", piece: string) {
    setMessages((prev) => {
      const last = prev[prev.length - 1];
      const reply = last?.role === "assistant" ? last : { role: "assistant" as const, text: "", turn: replyTurn.current ?? undefined };
      const updated = { ...reply, [kind]: (reply[kind] ?? "") + piece };
      return last === reply ? [...prev.slice(0, -1), updated] : [...prev, updated];
    });
  }

  function addTaskCard(role: "plan" | "agents", texts: string[], job?: number) {
    const tasks: Task[] = texts.map((text) => ({ text, status: job ? "running" : "pending" }));
    setMessages((prev) => [...prev, { role, text: "", tasks, job }]);
  }

  // For the timers: null when the request fails; a failure that means the server is down shows the banner.
  async function poll(url: string) {
    try {
      const response = await fetch(url);
      setServerDown(response.status >= 500);
      return response.ok ? response.json() : null;
    } catch {
      setServerDown(true);
      return null;
    }
  }

  async function checkJobs() {
    const jobs: Job[] | null = await poll(`/jobs?session_id=${sessionId}`);
    if (!jobs) return;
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

  async function checkMemory(pending: { session: string; turn: number; since: number }) {
    const result = (await poll(`/memory/changes?session_id=${pending.session}&turn=${pending.turn}`)) ?? { done: true, changes: [] };
    if (!result.done && Date.now() - pending.since < 60_000) return;
    setMemoryPending(null);
    if (!result.changes.length) return;
    addMessage("info", describeMemory(result.changes));
    setMemoryVersion((n) => n + 1);
  }

  async function checkApprovals() {
    const waiting: Approval[] | null = await poll(`/approvals?session_id=${sessionId}`);
    if (!waiting) return;
    setApprovals(waiting.filter((approval) => !answered.current.has(approval.id)));
  }

  function answerApproval(approval: Approval, allowed: boolean) {
    answered.current.add(approval.id);
    setApprovals((prev) => prev.filter((a) => a.id !== approval.id));
    postJson("/approve", { session_id: sessionId, id: approval.id, allowed })
      .then(() => {
        if (!allowed) addMessage("info", `Denied ${approval.name} for ${approval.who || "Forgeline"}.`);
      })
      .catch((error) => {
        // The agent is still waiting, so the card comes back for another try.
        answered.current.delete(approval.id);
        setApprovals((prev) => [...prev, approval]);
        toast(`Couldn't send your answer. ${errorText(error)}`, "error");
      });
  }

  function toggleApproval() {
    const on = !approvalMode;
    setApprovalMode(on);
    toast(
      on
        ? "Approval mode on: Forgeline asks before it changes files or runs code."
        : "Approval mode off: Forgeline changes files and runs code without asking.",
    );
  }

  // Pasted, dropped or picked files: the images are shrunk and wait under the box until the message is sent.
  // Images go with the next message; documents are saved into the workspace for search.
  function addFiles(files: File[]) {
    addImages(files);
    const others = files.filter((file) => !file.type.startsWith("image/"));
    if (others.length && !canAttachDocuments) {
      addMessage("info", "Attaching documents needs Search documents on in Settings.");
      return;
    }
    others.forEach(attachDocument);
  }

  async function attachDocument(file: File) {
    const id = `${file.name}-${Date.now()}-${Math.random()}`;
    setDocumentChips((prev) => [...prev, { id, name: file.name, status: "saving…" }]);
    const update = (chip: Partial<DocumentChip>) =>
      setDocumentChips((prev) => prev.map((c) => (c.id === id ? { ...c, ...chip } : c)));
    try {
      const saved = await uploadDocument(file);
      update({ name: saved.name, status: "ready", path: saved.path, pendingId: saved.pending_id });
    } catch (error) {
      update({ status: error instanceof Error ? error.message : String(error), failed: true });
    }
  }

  // A file that was never sent is deleted; one attached before (it has a path) only leaves the composer.
  function removeChip(chip: DocumentChip) {
    if (chip.pendingId) discardDocument(chip.pendingId).catch(() => {});
    setDocumentChips((prev) => prev.filter((c) => c.id !== chip.id));
  }

  async function addImages(files: File[]) {
    const pictures = files.filter((file) => file.type.startsWith("image/"));
    if (pictures.length === 0) return;
    if (!canSeeImages) return addMessage("info", "No model here can read images: pick one that can, or set a Vision model in Settings.");
    try {
      const urls = await Promise.all(pictures.map(shrinkImage));
      setAttachments((prev) => [...prev, ...urls].slice(0, MAX_IMAGES));
    } catch {
      addMessage("error", "Couldn't read that image.");
    }
  }

  function toggleIncognito() {
    const on = !incognito;
    setIncognito(on);
    toast(on ? "Incognito on: nothing is remembered or recalled until you turn it off." : "Incognito off: memory works as usual.");
  }

  function toggleResearch() {
    const on = !researchMode;
    setResearchMode(on);
    toast(
      on
        ? "Research mode on: every message starts a web research run with a cited report."
        : "Research mode off: messages go to Forgeline as usual.",
    );
  }

  function setTaskStatus(role: "plan" | "agents", index: number, status: Task["status"]) {
    setMessages((prev) => {
      const at = prev.findLastIndex((m) => m.role === role);
      const tasks = prev[at].tasks!.map((task, i) => (i === index ? { ...task, status } : task));
      return prev.map((m, i) => (i === at ? { ...m, tasks } : m));
    });
  }

  function clearChat() {
    if (!loading) showChat(crypto.randomUUID(), []);
  }

  async function refreshChats() {
    try {
      setChats(await listChats());
    } catch (error) {
      toast(errorText(error), "error");
    }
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
    try {
      await pinChat(chat.id, !chat.pinned);
      refreshChats();
    } catch (error) {
      toast(`Couldn't pin that chat. ${errorText(error)}`, "error");
    }
  }

  async function removeChat(chat: ChatSummary) {
    setToDelete(null);
    let forgotten = 0;
    try {
      forgotten = await deleteChat(chat.id, forgetToo);
    } catch (error) {
      return toast(`Couldn't delete that chat. ${errorText(error)}`, "error");
    }
    if (chat.id === sessionId) showChat(crypto.randomUUID(), []);
    refreshChats();
    if (forgetToo) {
      addMessage("info", `Forgot ${forgotten} ${forgotten === 1 ? "memory" : "memories"} learned in that chat.`);
      setMemoryVersion((version) => version + 1);
    }
  }

  async function removeAllChats() {
    setDeleteAllOpen(false);
    let forgotten = 0;
    try {
      for (const chat of chats) forgotten += await deleteChat(chat.id, forgetToo);
    } catch (error) {
      toast(`Couldn't delete every chat. ${errorText(error)}`, "error");
    }
    showChat(crypto.randomUUID(), []);
    refreshChats();
    if (forgetToo) {
      addMessage("info", `Forgot ${forgotten} ${forgotten === 1 ? "memory" : "memories"} learned in those chats.`);
      setMemoryVersion((version) => version + 1);
    }
  }

  // A chat's session id is also its id in the sidebar and in Inspect.
  function showChat(id: string, saved: ChatMessage[]) {
    dictation.cancel();
    setSessionId(id);
    setMessages(saved);
    setNextPrompt("");
    suggestFor.current = "";
    moves.current++;
    setInbox([]); // undelivered reports are picked up again from /jobs when we come back
    setApprovals([]);
    setResearchMode(false);
    setAttachments([]);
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
    const progress: ChatMessage = { role: "info", text: "Compacting the chat…" };
    const replaceProgress = (result: ChatMessage, kept = 0) =>
      setMessages((prev) => {
        const rest = prev.filter((m) => m !== progress);
        const at = keptStart(rest, rest.length, kept);
        return [...rest.slice(0, at), result, ...rest.slice(at)];
      });
    setMessages((prev) => [...prev, progress]);
    try {
      const data = await postJson("/compact", { messages: history, session_id: sessionId });
      const note = "Compacted: the earlier messages were summarized to save space.";
      replaceProgress({ role: "info", text: note, summary: data.summary }, data.kept ?? 0);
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

  // Counted once per model call and kept until the next.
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

  const openPanel: PanelName | null = inspectOpen
    ? "inspect"
    : memoryOpen
      ? "memory"
      : documentsOpen
        ? "documents"
        : feedbackOpen
          ? "feedback"
          : settingsOpen
            ? "settings"
            : null;

  function openPanelByName(panel: PanelName) {
    if (panel === "inspect") openInspect();
    if (panel === "memory") setMemoryOpen(true);
    if (panel === "documents") setDocumentsOpen(true);
    if (panel === "feedback") setFeedbackOpen(true);
    if (panel === "settings") setSettingsOpen(true);
  }

  function openInspect() {
    setInspectOpen(true);
    setSelected(null);
    refreshInspect();
  }

  async function refreshInspect() {
    try {
      const response = await fetch(`/inspect?session_id=${sessionId}`);
      if (!response.ok) throw new Error(`Inspect failed (${response.status}).`);
      setTurns(await response.json());
      setInspectError("");
    } catch (error) {
      setInspectError(errorText(error));
    }
  }

  async function openModelPicker() {
    let data;
    try {
      const response = await fetch("/models");
      data = await response.json();
      if (!response.ok) throw new Error(data.detail);
    } catch (error) {
      return addMessage("error", errorText(error));
    }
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
      setCanSeeImages(Boolean(data.images));
    } catch (error) {
      addMessage("error", errorText(error));
    } finally {
      setLoading(false);
    }
  }

  async function showListing(url: string, what: string) {
    const response = await fetch(url);
    const data = await response.json();
    if (!response.ok) return addMessage("error", data.detail ?? `Could not list ${what}.`);
    addMessage("listing", data.text);
  }

  const commands = [
    { name: "/inspect", description: "Show what was sent to the model and what it returned", run: openInspect },
    { name: "/clear", description: "Clear the chat and start fresh", run: clearChat, disabled: loading },
    { name: "/model", description: "Choose which model to use", run: openModelPicker, disabled: loading },
    { name: "/tokens", description: "Show where the chat's tokens go", run: toggleBreakdown },
    { name: "/compact", description: "Summarize the chat now to free up space", run: compactChat, disabled: loading },
    { name: "/plan", description: "Plan a big task, then do it step by step", run: () => setInput("/plan ") },
    { name: "/ask", description: "Ask your indexed files, with citations", run: () => setInput("/ask ") },
    { name: "/research", description: "Turn research mode on or off; /research <question> researches once", run: toggleResearch },
    { name: "/worktrees", description: "List the git worktrees in the workspace", run: () => showListing("/worktrees", "worktrees") },
    { name: "/mcp", description: "List the MCP servers and their tools", run: () => showListing("/mcp", "MCP servers") },
    { name: "/hooks", description: "List the hooks that run at each event", run: () => showListing("/hooks", "hooks") },
    { name: "/settings", description: "Open the settings: model, limits, approval, MCP servers, hooks", run: () => setSettingsOpen(true) },
    { name: "/feedback", description: "Open the feedback page: see the 👎 ratings", run: () => setFeedbackOpen(true) },
    { name: "/index", description: "Open the documents page at the index: size, health and search quality", run: () => setDocumentsOpen(true) },
    { name: "/documents", description: "Open the documents page: see or delete attached documents", run: () => setDocumentsOpen(true) },
    { name: "/memory", description: "Open the memory page: see, add, edit or delete what Forgeline remembers", run: () => setMemoryOpen(true) },
    { name: "/incognito", description: "Turn incognito on or off: nothing is remembered or recalled", run: toggleIncognito },
    { name: "/approval", description: "Turn asking before changes on or off", run: toggleApproval },
  ];
  type Command = (typeof commands)[number];

  const suggestions = input.startsWith("/") && !input.includes(" ")
    ? commands.filter((c) => c.name.startsWith(input) && (c.name !== "/ask" || canAttachDocuments))
    : [];
  const [highlighted, setHighlighted] = useState(0);

  function runCommand(command: Command) {
    if (command.disabled) return; // keep the text
    setInput("");
    command.run();
  }

  function onInputKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (modelList && modelList.models.length > 0) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        setModelHighlighted(step(modelHighlighted, event.key, modelList.models.length));
        return;
      }
      if (event.key === "Enter" && !event.nativeEvent.isComposing) {
        event.preventDefault();
        chooseModel(modelList.models[modelHighlighted]);
        return;
      }
    }
    if (event.key === "Tab" && !input && nextPrompt) {
      event.preventDefault();
      setInput(nextPrompt);
      return;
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
      setHighlighted(step(highlighted, event.key, suggestions.length));
    } else if (event.key === "Tab") {
      event.preventDefault();
      setInput(current.name);
    } else if (event.key === "Enter") {
      event.preventDefault();
      runCommand(current);
    }
  }

  useEffect(() => {
    const box = inputRef.current;
    if (!box) return;
    box.style.height = "auto"; // reset first, so it can shrink
    box.style.height = `${box.scrollHeight}px`;
  }, [input]);

  // After a reload, reopen the chat that was open; one that was never saved just starts fresh.
  // Before the effect below, which overwrites the stored id with this load's new one.
  useEffect(() => {
    const id = localStorage.getItem(OPEN_CHAT_KEY);
    if (id) loadChat(id).then((saved) => showChat(id, saved)).catch(() => {});
  }, []);

  useEffect(() => localStorage.setItem(OPEN_CHAT_KEY, sessionId), [sessionId]);

  useEffect(followSystemTheme, []);

  // If the backend can't list models, the model stays hidden.
  useEffect(() => {
    fetch("/models")
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        if (!data) return;
        setCurrentModel(data.current);
        setCanSeeImages(Boolean(data.images));
      })
      .catch(() => {});
    // New chats start with approval mode as the settings say.
    fetch("/settings")
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        if (!data) throw new Error("the backend answered with an error");
        applySettings(data);
      })
      .catch((error) => toast(`Couldn't load settings, so approval mode may not match them. ${errorText(error)}`, "error"));
  }, []);

  // After settings are loaded or saved: the header's model, and approval mode for this chat.
  function applySettings(data: SettingsData) {
    const value = (key: string) => data.settings.find((row) => row.key === key)?.value;
    setCurrentModel(String(value("model") ?? ""));
    setApprovalMode(Boolean(value("approval")));
    setCanAttachDocuments(Boolean(value("rag")));
    setCanDictate(Boolean(value("deepgram_key")));
    setCanSeeImages(Boolean(data.images));
  }

  // While Inspect is open and a reply streams, refresh it twice a second; once more at the end.
  useEffect(() => {
    if (!inspectOpen || !loading) return;
    const timer = setInterval(refreshInspect, 500);
    return () => {
      clearInterval(timer);
      refreshInspect();
    };
  }, [inspectOpen, loading]);

  // Memory is saved in the background after a reply; show what changed once it's done.
  useEffect(() => {
    if (!memoryPending || memoryPending.session !== sessionId) return;
    const timer = setInterval(() => checkMemory(memoryPending), 1000);
    return () => clearInterval(timer);
  }, [memoryPending, sessionId]);

  const jobsPending = messages.some((m) => m.job && !m.delivered);
  useEffect(() => {
    if (!jobsPending) return;
    const timer = setInterval(checkJobs, 2000);
    return () => clearInterval(timer);
  }, [jobsPending, sessionId]);

  // Any agent, sub agent or teammate may be waiting for an answer while a reply or a job runs.
  useEffect(() => {
    if (loading || jobsPending) {
      const timer = setInterval(checkApprovals, 1000);
      return () => clearInterval(timer);
    }
    setApprovals([]);
    setServerDown(false); // nothing checks any more, so the banner can't tell when the server is back
  }, [loading, jobsPending, sessionId]);

  // One at a time, only between replies: never mid-reply.
  useEffect(() => {
    if (loading || inbox.length === 0) return;
    const [next, ...rest] = inbox;
    setInbox(rest);
    setMessages((prev) => prev.map((m) => (m.job === next.job ? { ...m, delivered: true } : m)));
    sendMessage(next.report, false, true);
  }, [inbox, loading]);

  useEffect(() => {
    refreshChats();
  }, []);

  // Asked after the reply ends, so it never slows the reply down.
  useEffect(() => {
    const id = suggestFor.current;
    if (loading || !id) return;
    suggestFor.current = "";
    const move = moves.current;
    postJson("/suggest", { messages: toHistory(messages), session_id: id })
      .then((data) => {
        // Dropped if the user moved on (sent a message or switched chats) meanwhile.
        if (move !== moves.current) return;
        setNextPrompt(data.suggestion);
        if (inspectOpen) refreshInspect();
      })
      .catch(() => {});
  }, [loading, messages]);

  useEffect(() => {
    if (loading || !unsaved.current) return;
    unsaved.current = false;
    saveChat(sessionId, messages)
      .then(refreshChats)
      .catch((error) => {
        unsaved.current = true; // try again after the next reply
        toast(`Couldn't save this chat. ${errorText(error)}`, "error");
      });
  }, [loading, messages]);

  // Read through a ref, so the one window listener always sees this render's state.
  const onShortcut = useRef<(event: globalThis.KeyboardEvent) => void>(() => {});
  onShortcut.current = (event) => {
    if (document.querySelector("dialog[open]") || drawerOpen || modelList) return; // those handle their own keys
    const typing = event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement;
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      setInput("/");
      inputRef.current?.focus();
    } else if (event.key === "Escape" && suggestions.length > 0) {
      setInput("");
    } else if (event.key === "Escape" && loading) {
      stopReply();
    } else if (event.key === "?" && !typing) {
      event.preventDefault();
      setShortcutsOpen(true);
    }
  };
  useEffect(() => {
    const listener = (event: globalThis.KeyboardEvent) => onShortcut.current(event);
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, []);

  useDismiss(drawerOpen, () => setDrawerOpen(false));
  useDismiss(modelList !== null, closeModelPicker, (target) => modelPickerRef.current?.contains(target) ?? false);

  return (
    <div className="app">
      <Sidebar
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        chats={chats}
        activeId={sessionId}
        disabled={loading}
        onNew={() => {
          setDrawerOpen(false);
          clearChat();
        }}
        onOpen={(id) => {
          setDrawerOpen(false);
          openChat(id);
        }}
        onPin={togglePin}
        onDelete={(chat) => {
          setForgetToo(false);
          setToDelete(chat);
        }}
      />
      <ConfirmDialog
        open={toDelete !== null}
        title="Delete chat?"
        message={`"${toDelete?.title ?? ""}" will be deleted. This can't be undone. ${
          forgetToo
            ? "What Forgeline learned in it will be forgotten too."
            : "What Forgeline learned in it stays in memory: see the Memory page to change it."
        }`}
        confirmLabel="Delete"
        danger
        option={{ label: "Also forget what I learned in this chat", checked: forgetToo, onChange: setForgetToo }}
        onConfirm={() => toDelete && removeChat(toDelete)}
        onCancel={() => setToDelete(null)}
      />
      <ConfirmDialog
        open={deleteAllOpen}
        title="Delete all chats?"
        message={`All ${chats.length} chats will be deleted, pinned ones too. This can't be undone. ${
          forgetToo
            ? "What Forgeline learned in them will be forgotten too."
            : "What Forgeline learned in them stays in memory: see the Memory page to change it."
        }`}
        confirmLabel="Delete all"
        danger
        option={{ label: "Also forget what I learned in these chats", checked: forgetToo, onChange: setForgetToo }}
        onConfirm={removeAllChats}
        onCancel={() => setDeleteAllOpen(false)}
      />
      <Toasts toasts={toasts} />
      <div className="chat-area">
        <Header
          model={currentModel}
          loading={loading}
          openPanel={openPanel}
          onModelClick={openModelPicker}
          onMenu={() => setDrawerOpen(true)}
          onOpen={openPanelByName}
        />
        {serverDown && (
          <div className="server-down" role="alert">
            Can't reach the Forgeline server. Retrying…
          </div>
        )}

        <InspectPanel
          open={inspectOpen}
          turns={turns}
          error={inspectError}
          onRetry={refreshInspect}
          selected={selected}
          onSelect={setSelected}
          onClose={() => setInspectOpen(false)}
        />

        <Panel open={shortcutsOpen} title="Keyboard shortcuts" onClose={() => setShortcutsOpen(false)}>
          <dl className="shortcuts">
            {SHORTCUTS.map(([keys, action]) => (
              <div key={keys}>
                <dt>
                  <kbd>{keys}</kbd>
                </dt>
                <dd>{action}</dd>
              </div>
            ))}
          </dl>
        </Panel>

        <SettingsPanel
          open={settingsOpen}
          onClose={() => setSettingsOpen(false)}
          onSaved={applySettings}
          chatCount={chats.length}
          onDeleteAllChats={() => {
            setForgetToo(false);
            setDeleteAllOpen(true);
          }}
        />

        <MemoryPanel
          open={memoryOpen}
          version={memoryVersion}
          chatIds={chats.map((chat) => chat.id)}
          canOpenChat={!loading}
          onOpenChat={(id) => {
            setMemoryOpen(false);
            openChat(id);
          }}
          onClose={() => setMemoryOpen(false)}
        />

        <DocumentsPanel open={documentsOpen} onClose={() => setDocumentsOpen(false)} />
        <FeedbackPanel open={feedbackOpen} onClose={() => setFeedbackOpen(false)} />

        <MessageList
          messages={messages}
          chatId={sessionId}
          loading={loading}
          onExample={(prompt) => sendMessage(prompt)}
          listRef={scroll.ref}
          onScroll={scroll.onScroll}
        />
        {scroll.scrolledUp && (
          <div className="latest-anchor">
            <button type="button" className="latest-button" onClick={scroll.jumpToLatest}>
              <Icon name="down" size={14} /> Latest
            </button>
          </div>
        )}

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
          {approvals.length > 0 && <ApprovalCards approvals={approvals} onAnswer={answerApproval} />}
          {documentChips.length > 0 && (
            <div className="document-chips">
              {documentChips.map((chip) => (
                <div key={chip.id} className={`document-chip ${chip.failed ? "failed" : ""}`} title={chip.path ?? chip.name}>
                  <span className="document-name">{chip.name}</span>
                  <span className="document-status">· {chip.status}</span>
                  <button
                    type="button"
                    aria-label={`Remove ${chip.name}`}
                    title="Remove"
                    onClick={() => removeChip(chip)}
                  >
                    ✕
                  </button>
                </div>
              ))}
            </div>
          )}
          {attachments.length > 0 && (
            <div className="attachments">
              {attachments.map((url, i) => (
                <div key={i} className="attachment">
                  {/* eslint-disable-next-line @next/next/no-img-element -- a data URL, nothing for next/image to optimize */}
                  <img src={url} alt={`Image ${i + 1}`} />
                  <button
                    type="button"
                    aria-label={`Remove image ${i + 1}`}
                    onClick={() => setAttachments((prev) => prev.filter((_, j) => j !== i))}
                  >
                    ✕
                  </button>
                </div>
              ))}
            </div>
          )}
          <div
            className="composer"
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => {
              event.preventDefault();
              addFiles(Array.from(event.dataTransfer.files));
            }}
          >
            <div className={`composer-input ${nextPrompt && !input ? "has-suggestion" : ""}`}>
              <textarea
                id="chat-input"
                aria-label="Message"
                ref={inputRef}
                rows={1}
                value={input}
                onChange={(event) => {
                  setInput(event.target.value);
                  setHighlighted(0);
                }}
                onKeyDown={onInputKeyDown}
                onPaste={(event) => {
                  const files = Array.from(event.clipboardData.files);
                  if (!files.some((file) => file.type.startsWith("image/"))) return; // plain text pastes as usual
                  event.preventDefault();
                  addImages(files);
                }}
                placeholder={nextPrompt || "Ask Forgeline anything…"}
                autoComplete="off"
                autoFocus
              />
              {nextPrompt && !input && (
                <span className="composer-suggestion" aria-hidden="true">{nextPrompt}</span>
              )}
            </div>
            <input
              ref={fileInput}
              type="file"
              accept={canAttachDocuments ? `image/*,${DOCUMENT_TYPES}` : "image/*"}
              multiple
              hidden
              onChange={(event) => {
                addFiles(Array.from(event.target.files ?? []));
                event.target.value = ""; // so picking the same file again still works
              }}
            />
            <button
              type="button"
              className="attach-button"
              onClick={() => fileInput.current?.click()}
              disabled={!canSeeImages && !canAttachDocuments}
              aria-label={canAttachDocuments ? "Attach images or documents" : "Attach images"}
              title={attachTitle(canSeeImages, canAttachDocuments)}
            >
              <Icon name="attach" size={17} />
            </button>
            {canDictate && (
              <button
                type="button"
                className={`attach-button mic-button ${dictation.listening ? "on" : ""}`}
                onClick={toggleDictation}
                aria-label="Voice input"
                aria-pressed={dictation.listening}
                title={dictation.listening ? "Stop listening" : "Speak your message"}
              >
                <Icon name="microphone" size={17} />
              </button>
            )}
            <button
              type="button"
              className={`research-toggle ${researchMode ? "on" : ""}`}
              onClick={toggleResearch}
              aria-pressed={researchMode}
              title="Research mode: every message starts a web research run"
            >
              Research
            </button>
            <button
              type="button"
              className={`research-toggle ${incognito ? "on" : ""}`}
              onClick={toggleIncognito}
              aria-pressed={incognito}
              title="Incognito: nothing is remembered or recalled"
            >
              Incognito
            </button>
            {replying ? (
              // type="button": Enter still submits the form, so /inspect works mid-reply.
              <button type="button" className="send-button stop-button" onClick={stopReply} aria-label="Stop" title="Stop">
                <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
                  <rect x="5" y="5" width="14" height="14" rx="2.5" fill="currentColor" />
                </svg>
              </button>
            ) : (
              // Never disabled, so Enter works for /inspect during e.g. /compact; "busy" only dims it.
              <button type="submit" className={`send-button ${loading || (!input.trim() && !attachments.length) ? "busy" : ""}`} aria-label="Send">
                <Icon name="send" size={18} strokeWidth={2.2} />
              </button>
            )}
          </div>
          <p className="composer-hint">
            {incognito && <strong className="research-hint">Incognito: nothing is remembered or recalled · </strong>}
            {researchMode && <strong className="research-hint">Research on · every message starts a research run · </strong>}
            {approvalMode ? "Asks before changes" : "Changes without asking"} ·{" "}
            {nextPrompt && !input ? "Tab to use the suggestion · " : ""}Enter to send · Shift+Enter for a new line · / for commands
          </p>
        </form>
      </div>
    </div>
  );
}

// Arrow keys move a highlight through a list, wrapping at both ends.
function step(index: number, key: string, count: number) {
  return (index + (key === "ArrowDown" ? 1 : -1) + count) % count;
}

// Where the last `kept` turns before `end` start, counting messages toHistory sends as the user's.
function keptStart(messages: ChatMessage[], end: number, kept: number) {
  let at = end;
  for (let i = end - 1; i >= 0 && kept > 0; i--) {
    const m = messages[i];
    if ((m.role === "user" || m.role === "notification") && (m.text || m.images?.length) && !m.blocked) {
      at = i;
      kept--;
    }
  }
  return at;
}

function lastSent(messages: ChatMessage[]) {
  return messages.findLastIndex((m) => m.role === "user");
}
