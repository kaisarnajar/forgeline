// Talking to the backend: requests, the /chat event stream, and what's sent as the chat history.

import { ChatMessage } from "./types";

// POST JSON and read the JSON answer; throws the backend's error message if it failed.
export async function postJson(url: string, body: unknown) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail);
  return data;
}

// POST to /chat and call onEvent for each Server-Sent Event as it arrives.
// SSE is "data: {json}" blocks separated by a blank line. Aborting `signal` drops the stream.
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

// The chat as the model sees it: only user/assistant text, and the latest summary replaces
// everything before it. The summary wording must match the backend's summary_message.
export function toHistory(messages: ChatMessage[]) {
  const last = messages.findLastIndex((m) => m.summary);
  const summary =
    last === -1
      ? []
      : [{ role: "system", content: `Summary of the conversation so far: ${messages[last].summary}` }];
  const recent = messages
    .slice(last + 1)
    .filter((m) => (m.role === "user" || m.role === "assistant" || m.role === "notification") && m.text)
    .map((m) => ({ role: m.role === "notification" ? "user" : m.role, content: m.text }));
  return [...summary, ...recent];
}

// A tool line for the chat, showing one argument (path/pattern/command/skill), never e.g. a whole file.
export function describeTool(tool: { name: string; arguments: string }) {
  try {
    const args = JSON.parse(tool.arguments);
    if (tool.name === "team") // e.g. "Team: hire sam" or "Team: run (5 tasks)"
      return `Team: ${args.action}${args.teammate ? ` ${args.teammate}` : ""}${args.tasks ? ` (${args.tasks.length} tasks)` : ""}`;
    const shown = args.path ?? args.pattern ?? args.command ?? args.skill ?? args.branch ?? Object.values(args)[0];
    return shown === undefined ? `Used ${tool.name}` : `Used ${tool.name}: ${shown}`;
  } catch {
    return `Used ${tool.name}`;
  }
}

export function errorText(error: unknown) {
  return `Error: ${error instanceof Error ? error.message : String(error)}`;
}

// Saved chats (the sidebar). The backend keeps them in memory for now.
export async function listChats() {
  const response = await fetch("/chats");
  return response.ok ? response.json() : [];
}

export async function loadChat(id: string): Promise<ChatMessage[]> {
  const response = await fetch(`/chats/${id}`);
  if (!response.ok) throw new Error("Could not open that chat.");
  return (await response.json()).messages;
}

export async function saveChat(id: string, messages: ChatMessage[]) {
  await fetch(`/chats/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ messages }),
  });
}

export async function pinChat(id: string, pinned: boolean) {
  await fetch(`/chats/${id}/pin`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pinned }),
  });
}

export async function deleteChat(id: string) {
  await fetch(`/chats/${id}`, { method: "DELETE" });
}
