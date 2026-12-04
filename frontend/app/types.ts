// Types shared by the chat page and its components.

export type Task = { text: string; status: "pending" | "running" | "done" | "failed" };

export type ChatMessage = {
  // plan = the task list; agents = the sub agents card; section = a step header like "Step 1 of 3: ...";
  // notification = a background job's results, sent to the main agent like a user message;
  // listing = a command's output, like /worktrees (never sent to the model)
  role: "user" | "assistant" | "error" | "info" | "tool" | "plan" | "agents" | "section" | "notification" | "listing";
  text: string;
  reasoning?: string;
  summary?: string; // on a compaction note: replaces every message before it
  tasks?: Task[]; // on a plan or agents message
  job?: number; // on an agents card for a background job
  delivered?: boolean; // on that card, once the job's report went to the main agent
};

// A saved chat in the sidebar.
export type ChatSummary = { id: string; title: string; pinned: boolean };

// A background job from /jobs.
export type Job = {
  id: number;
  status: Task["status"][];
  done: boolean;
  report: string | null; // the message for the main agent, once done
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
