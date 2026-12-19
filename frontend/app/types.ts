export type Task = { text: string; status: "pending" | "running" | "done" | "failed" };

export type CitationSource = { n: number; source: string; text: string };
export type Citations = { sources: CitationSource[]; bad: string[] };

export type ChatMessage = {
  // plan: task list; agents: sub agents card; listing: command output, never sent to the model
  role: "user" | "assistant" | "error" | "info" | "tool" | "plan" | "agents" | "section" | "notification" | "listing";
  text: string;
  reasoning?: string;
  summary?: string; // on a compaction note: replaces every message before it
  tasks?: Task[];
  job?: number;
  delivered?: boolean; // on that card, once the job's report went to the main agent
  blocked?: boolean; // a user message a hook blocked: never sent to the model again
  images?: string[]; // on a user message: data URLs
  documents?: AttachedDocument[]; // on a user message: documents attached with it
  citations?: Citations; // on a /ask answer: its sources, and the citations that don't match one
  turn?: number; // on a reply: its Inspect turn, so a rating points at it
};

export type AttachedDocument = { name: string; path: string; pendingId?: string }; // path is relative to the workspace; "" while held

export type ChatSummary = { id: string; title: string; pinned: boolean; updated: string };

// A tool call waiting for Allow or Deny; who is "" for the main agent.
export type Approval = { id: number; who: string; name: string; arguments: string };

export type Job = {
  id: number;
  status: Task["status"][];
  done: boolean;
  report: string | null;
};

export type Usage = {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
};

export type ModelList = {
  current: string;
  models: string[];
};

// {} while counting, then the /tokens answer or an error.
export type TokenBreakdown = {
  parts?: { label: string; tokens: number }[];
  total?: number;
  error?: string;
  usage?: Usage; // the call these counts are for, to tell when they're stale
};
