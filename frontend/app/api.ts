import { ChatMessage } from "./types";

export async function postJson(url: string, body: unknown, method: "POST" | "PUT" = "POST") {
  const response = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail);
  return data;
}

export async function deleteJson(url: string) {
  const response = await fetch(url, { method: "DELETE" });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail);
  return data;
}

// Attached documents go up as the raw file, so the backend needs no form parser.
// A new file is held as pending_id until its message is sent; a file already attached before comes back with its path.
export async function uploadDocument(file: File): Promise<{ name: string; path?: string; pending_id?: string }> {
  const response = await fetch(`/documents?name=${encodeURIComponent(file.name)}`, { method: "POST", body: file });
  const data = await response.json().catch(() => ({ detail: `Upload failed (${response.status}).` }));
  if (!response.ok) throw new Error(data.detail);
  return data;
}

export async function discardDocument(pendingId: string) {
  await fetch(`/documents/pending/${pendingId}`, { method: "DELETE" });
}

// SSE: "data: {json}" blocks separated by a blank line.
export async function streamChat(body: unknown, onEvent: (data: any) => void, signal?: AbortSignal) {
  const response = await fetch("/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`);

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const events = buffer.split("\n\n");
    buffer = events.pop() ?? ""; // may be incomplete
    for (const event of events) onEvent(JSON.parse(event.replace(/^data: /, "")));
  }
}

// The summary wording must match the backend's summary_message.
export function toHistory(messages: ChatMessage[]) {
  const last = messages.findLastIndex((m) => m.summary);
  const summary =
    last === -1
      ? []
      : [{ role: "system", content: `Summary of the conversation so far: ${messages[last].summary}` }];
  const recent = messages
    .slice(last + 1)
    .filter((m) => (m.role === "user" || m.role === "assistant" || m.role === "notification") && (m.text || m.images?.length || m.documents?.length) && !m.blocked)
    .map((m) => ({ role: m.role === "notification" ? "user" : m.role, content: withDocuments(m), ...(m.images?.length ? { images: m.images } : {}) }));
  return [...summary, ...recent];
}

// The model only sees text, so it is told which attached files "this file" means.
function withDocuments(message: ChatMessage) {
  const paths = (message.documents ?? []).flatMap((document) => (document.path ? [document.path] : [])); // a held file has no path yet
  if (!paths.length) return message.text;
  const attached = `Attached: ${paths.join(", ")}`;
  return message.text ? `${message.text}\n\n${attached}` : attached;
}

// A hook's chat line, like "Hook blocked edit_file: config/ is protected".
export function describeHook(hook: { event: string; status: string; text: string; tool: string; who: string }) {
  const where = [hook.tool, hook.who].filter(Boolean).join(", ");
  const label = `${hook.event}${where ? ` (${where})` : ""}`;
  if (hook.status === "blocked") return `Hook blocked ${hook.tool || "this message"}: ${hook.text}`;
  if (hook.status === "failed") return `Hook failed in ${label}: ${hook.text}`;
  return `Hook in ${label}: ${hook.text}`;
}

// One turn's memory changes as a chat line, like 'Memory: remembered "The user plays the guitar"'.
export function describeMemory(changes: { op: string; text: string; old: string }[]) {
  const parts = changes.map((change) => {
    if (change.op === "ADD") return `remembered "${change.text}"`;
    if (change.op === "UPDATE") return `updated "${change.old}" → "${change.text}"`;
    if (change.op === "DELETE") return `forgot "${change.text}"`;
    if (change.op === "TRIM") return `forgot "${change.text}" (memory full)`;
    return `kept a ${change.text} out of memory`;
  });
  return `Memory: ${parts.join(" · ")}`;
}

// Shows one argument, never e.g. a whole file.
export function describeTool(tool: { name: string; arguments: string }) {
  try {
    const args = JSON.parse(tool.arguments);
    if (tool.name === "team")
      return `Team: ${args.action}${args.teammate ? ` ${args.teammate}` : ""}${args.tasks ? ` (${args.tasks.length} tasks)` : ""}`;
    const shown = args.path ?? args.pattern ?? args.command ?? args.skill ?? args.branch ?? Object.values(args)[0];
    return shown === undefined ? `Used ${tool.name}` : `Used ${tool.name}: ${shown}`;
  } catch {
    return `Used ${tool.name}`;
  }
}

const SERVER_NAMES: Record<string, string> = { github: "GitHub", deepwiki: "DeepWiki", mslearn: "Microsoft Learn" };

function serverName(server: string) {
  return SERVER_NAMES[server] ?? server.charAt(0).toUpperCase() + server.slice(1);
}

// "Used mcp__github__list_commits: x" reads as "GitHub · list commits: x". Done when shown, so saved chats read the same.
export function friendlyToolText(text: string) {
  const search = text.match(/^Used tool_search: select:(.*)$/s);
  if (search) {
    const servers = [...search[1].matchAll(/mcp__(.+?)__/g)].map((match) => serverName(match[1]));
    return servers.length ? `Loaded ${[...new Set(servers)].join(", ")} tools` : "Loaded tools";
  }
  if (text.startsWith("Used tool_search: ")) return `Searched for tools: ${text.slice(18)}`;
  const mcp = text.match(/^Used mcp__(.+?)__([^:\s]+)(.*)$/s);
  if (mcp) return `${serverName(mcp[1])} · ${mcp[2].replace(/[_-]/g, " ")}${mcp[3]}`;
  return text;
}

export function errorText(error: unknown) {
  return `Error: ${error instanceof Error ? error.message : String(error)}`;
}

export async function listChats() {
  const response = await fetch("/chats");
  if (!response.ok) throw new Error(`Couldn't load your chats (${response.status}).`);
  return response.json();
}

export async function loadChat(id: string): Promise<ChatMessage[]> {
  const response = await fetch(`/chats/${id}`);
  if (!response.ok) throw new Error("Could not open that chat.");
  return (await response.json()).messages;
}

export async function saveChat(id: string, messages: ChatMessage[]) {
  const response = await fetch(`/chats/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ messages }),
  });
  if (!response.ok) throw new Error(`Saving failed (${response.status}).`);
}

export async function pinChat(id: string, pinned: boolean) {
  const response = await fetch(`/chats/${id}/pin`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pinned }),
  });
  if (!response.ok) throw new Error(`Pinning failed (${response.status}).`);
}

// forget: also delete the memories first learned in this chat; returns how many went.
export async function deleteChat(id: string, forget = false): Promise<number> {
  const response = await fetch(`/chats/${id}${forget ? "?forget=true" : ""}`, { method: "DELETE" });
  if (!response.ok) throw new Error(`Deleting failed (${response.status}).`);
  return (await response.json()).forgotten ?? 0;
}
