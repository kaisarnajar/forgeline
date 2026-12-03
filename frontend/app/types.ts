// Types shared by the chat page and its components.

export type Task = { text: string; status: "pending" | "running" | "done" | "failed" };

export type ChatMessage = {
  // plan = the task list; agents = the sub agents card; section = a step header like "Step 1 of 3: ..."
  role: "user" | "assistant" | "error" | "info" | "tool" | "plan" | "agents" | "section";
  text: string;
  reasoning?: string;
  summary?: string; // on a compaction note: replaces every message before it
  tasks?: Task[]; // on a plan or agents message
};

// Token counts the model reports at the end of each call.
export type Usage = {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
};

// The backend's /models answer.
export type ModelList = {
  current: string;
  models: string[];
};

// The token breakdown panel: {} while counting, then the /tokens answer or an error.
export type TokenBreakdown = {
  parts?: { label: string; tokens: number }[];
  total?: number;
  error?: string;
  usage?: Usage; // the call these counts are for, to tell when they're stale
};
