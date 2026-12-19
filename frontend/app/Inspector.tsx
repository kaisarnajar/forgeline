"use client";

import { ReactNode, useEffect, useRef, useState } from "react";
import JsonTree from "./JsonTree";

type ToolCall = { id: string; function: { name: string; arguments: string } };

type Message = {
  role: string;
  content: string;
  tool_call_id?: string;
};

type ModelResponse = {
  errors?: unknown[];
  choices?: { message: { content: string; reasoning?: string; tool_calls?: ToolCall[] }; finish_reason?: string | null }[];
  usage?: { prompt_tokens: number } | null;
};

type Step = {
  request: { messages: Message[] };
  response: ModelResponse | null; // null until the model starts replying
  purpose: "agent" | "summary" | "plan" | "safety" | "suggestion" | "clarify" | "brief" | "research_plan" | "sufficiency" | "report" | "verify" | "repair" | "image" | "extract" | "decide" | "rerank" | "hyde" | "ask" | "rewrite"; // summary = compaction; safety = the check on each new message
  subagent: number | string | null; // sub agent number or teammate name; null for the main agent
  retries?: { attempt: number; reason: string; wait: number }[]; // failed tries before this one worked
  at?: number; // when the call happened, so searches can sit among the calls
};

type RecalledMemory = {
  text: string;
  category: string;
  score: number;
  scores: { relevance: number; recency: number; importance: number };
};

type MemoryChange = { op: string; text: string; old: string };

type RankedChunk = { source: string; similarity?: number; rank?: number; score?: number; rerank?: number; ranks?: Record<string, number> };

type DocSearch = {
  query: string;
  path: string;
  file_pattern: string;
  room: number; // tokens the results could take
  dense: RankedChunk[]; // top 10 of each list
  keyword: RankedChunk[];
  fused: RankedChunk[];
  chunks: RankedChunk[]; // what the model got
  found: number; // chunks wanted before the room was applied
  too_weak: number; // dense hits under the minimum similarity
  tokens: number;
  embed_ms: number;
  dense_ms: number;
  keyword_ms: number;
  rewrite?: string; // the follow-up as a standalone query
  hyde?: string; // a hypothetical answer embedded instead of the question
  embed_cache?: boolean; // the vector came from the query cache
  cached_question?: string; // the earlier question whose /ask answer was reused
  quarantined?: string[]; // chunks whose text was an attack, withheld at search time
  rerank?: RankedChunk[]; // the fused order after the side model's scores
  rerank_failed?: boolean;
  rerank_ms?: number;
  total_ms: number;
  at?: number; // when the search ran
};

export type Turn = {
  time: string;
  user: string;
  steps: Step[];
  memories?: RecalledMemory[]; // added under the user's message
  recall_ms?: number;
  memory_changes?: MemoryChange[]; // saved by extraction after the reply
  memories_left_out?: string[]; // they gave orders, so they weren't used
  searches?: DocSearch[]; // search_docs calls, by any agent
  hooks?: HookNote[]; // what each hook said or blocked
};

type HookNote = { event: string; status: "output" | "blocked" | "failed"; text: string; tool: string; who: string };

export type Selection = { turn: number; step: number }; // step is an index into entriesFor(turn), or MEMORY_ROW/HOOK_ROW

const MEMORY_ROW = -2; // not -1, which an empty turn already gives as "the newest call"
const HOOK_ROW = -4;

type Entry = { kind: "step"; index: number; at: number } | { kind: "search"; index: number; at: number };

// Model calls and searches in the order they happened; old turns without timestamps keep searches first.
function entriesFor(turn: Turn): Entry[] {
  const steps: Entry[] = turn.steps.map((step, index) => ({ kind: "step", index, at: step.at ?? 0 }));
  const searches: Entry[] = (turn.searches ?? []).map((search, index) => ({ kind: "search", index, at: search.at ?? 0 }));
  if ([...steps, ...searches].some((entry) => !entry.at)) return [...searches, ...steps];
  return [...steps, ...searches].sort((a, b) => a.at - b.at);
}

function Entry({ kind, title, children }: { kind: string; title: string; children?: ReactNode }) {
  return (
    <div className={`timeline-entry ${kind}`}>
      <div className="timeline-title">{title}</div>
      {children}
    </div>
  );
}

// "Sub agent 2 · " or "alice · " (a teammate); "" for the main agent.
function agentName(agent: Step["subagent"]) {
  if (agent === null) return "";
  return typeof agent === "string" ? `${agent} · ` : `Sub agent ${agent} · `;
}

const LABELS: Partial<Record<Step["purpose"], string>> = {
  plan: "Planning call",
  safety: "Safety check",
  summary: "Summary call",
  suggestion: "Suggestion call",
  clarify: "Clarify call",
  brief: "Research brief call",
  research_plan: "Research plan call",
  sufficiency: "Enough check",
  report: "Report call",
  verify: "Citation check",
  repair: "Report repair call",
  image: "Image description call",
  extract: "Memory extract call",
  decide: "Memory decision call",
  rerank: "Rerank call",
  hyde: "HyDE call",
  ask: "Answer call",
  rewrite: "Query rewrite call",
};

const ANSWER_TITLES: Partial<Record<Step["purpose"], string>> = {
  plan: "Plan",
  safety: "Verdict",
  summary: "Summary (sent instead of the earlier messages from now on)",
  suggestion: "Suggested next prompt (shown in the input box)",
  clarify: "Clear enough to research?",
  brief: "Research brief (saved as brief.md)",
  research_plan: "Research plan (checked, then saved as plan.json)",
  sufficiency: "Enough, or one more subtask? (saved as sufficiency.json)",
  report: "Report (streamed to the chat, saved as draft.md)",
  verify: "Verdict (saved in verify.json)",
  repair: "Fixed report (saved as report.md)",
  image: "Description (added to your message as text)",
  extract: "Facts (each one is then checked against your memories)",
  decide: "Decision",
  hyde: "Hypothetical answer (embedded instead of your question)",
};

function outcome(step: Step) {
  const message = step.response?.choices?.[0]?.message;
  const text = (message?.content ?? "").trim();
  if (step.response === null) return "waiting…";
  if (step.response.errors) return "error";
  if (message?.tool_calls?.length) return `→ ${message.tool_calls.map((call) => call.function.name).join(", ")}`;
  switch (step.purpose) {
    case "plan":
      return text === "NO PLAN" ? "→ no plan" : "→ plan";
    case "safety":
      // An empty reply with a finish reason means the provider's filter blocked the check.
      return (!text && step.response.choices?.[0]?.finish_reason) || text.toUpperCase().startsWith("UNSAFE") ? "→ refused" : "→ safe";
    case "summary":
      return "→ summary";
    case "suggestion":
      return "→ next prompt";
    case "clarify":
      return /"clear"\s*:\s*false/.test(text) ? "→ questions" : "→ clear";
    case "brief":
      return "→ brief";
    case "research_plan":
      return "→ plan";
    case "sufficiency":
      return /"done"\s*:\s*false/.test(text) ? "→ one more subtask" : "→ enough";
    case "report":
      return "→ report";
    case "verify":
      return /"not_supported"/.test(text) ? "→ not supported" : /"supported"/.test(text) ? "→ supported" : "→ unchecked";
    case "repair":
      return "→ fixed report";
    case "image":
      return "→ description";
    case "extract": {
      const facts = text.match(/"fact"\s*:/g)?.length ?? 0;
      return `→ ${facts} ${facts === 1 ? "fact" : "facts"}`;
    }
    case "decide":
      return `→ ${/"op"\s*:\s*"(\w+)"/.exec(text)?.[1] ?? "ADD"}`;
    case "hyde":
      return "→ hypothetical answer";
  }
  return step.subagent ? "→ result" : "→ answer";
}

function about(turn: Turn, step: Step, callNumber: number) {
  if (step.purpose === "plan") return "Your request was sent to the model to split into steps, or to reply NO PLAN if it is small.";
  if (step.purpose === "safety") return "Your message was first checked for harmful requests: SAFE carries on, UNSAFE is refused.";
  if (step.purpose === "suggestion") return "After the reply, the latest messages were sent so the model could guess your next prompt.";
  if (step.purpose === "clarify") return "Research first checks whether the question is clear, or whether to ask you something.";
  if (step.purpose === "brief") return "The question was rewritten into a research brief for the researchers.";
  if (step.purpose === "research_plan") return "The brief was split into a JSON plan: one subtask per researcher.";
  if (step.purpose === "sufficiency") return "The findings were compared with what done looks like, to decide on one more round.";
  if (step.purpose === "report") return "The researchers' findings, with numbered sources, were sent to write the cited report.";
  if (step.purpose === "verify") return "One cited sentence of the report was checked against excerpts of the pages it cites.";
  if (step.purpose === "image") return "The main model can't read images, so the vision model described yours as text.";
  if (step.purpose === "extract")
    return "After the reply, your own words (with a few earlier messages for context) were sent to find facts worth remembering.";
  if (step.purpose === "decide") return "One new fact was compared with the closest memories, to add, update, delete or skip it.";
  if (step.purpose === "hyde") return "The question was sent to the model to write a hypothetical answer; the dense search embedded that answer instead of the question.";
  if (step.purpose === "repair") return "The report was sent back with its unsupported sentences, to fix or remove them.";
  if (step.purpose === "summary") {
    return turn.user === "/compact"
      ? "You ran /compact, so the whole chat was sent to the model to be summarized."
      : "The chat was over the token limit, so the earlier messages were summarized first.";
  }
  if (callNumber > 1) return "Sent everything before again, now with the tool results.";
  if (typeof step.subagent === "string") return "Sent the teammate's history and its new assignment.";
  if (step.subagent) return "Sent the system prompt and its task (a fresh context).";
  return "Sent the system prompt and your message.";
}

function describe(turn: Turn, i: number) {
  const step = turn.steps[i];
  const sameAgent = (s: Step) => s.purpose === "agent" && s.subagent === step.subagent;
  const callNumber = turn.steps.slice(0, i + 1).filter(sameAgent).length;
  const kind = step.purpose !== "agent" ? step.purpose : step.subagent ? "sub" : "main";
  const label = LABELS[step.purpose] ?? `${agentName(step.subagent)}Model call ${callNumber}`;
  return { kind, label, outcome: outcome(step), callNumber, tokens: step.response?.usage?.prompt_tokens };
}

function StepDetails({ turn, index }: { turn: Turn; index: number }) {
  const step = turn.steps[index];
  const message = step.response?.choices?.[0]?.message;
  const { callNumber } = describe(turn, index);
  const sameAgent = (s: Step) => s.purpose === "agent" && s.subagent === step.subagent;
  // Tool results arrive in the same agent's next call, as "tool" messages.
  const nextMessages = turn.steps.slice(index + 1).find(sameAgent)?.request.messages ?? [];

  let result: ReactNode;
  if (step.response === null) result = <Entry kind="waiting" title="Waiting for the model..." />;
  else if (step.response.errors)
    result = (
      <Entry kind="error" title="Error">
        <pre>{JSON.stringify(step.response.errors, null, 2)}</pre>
      </Entry>
    );
  else if (message?.tool_calls?.length)
    result = message.tool_calls.map((call) => (
      <div key={call.id} className="inspect-tool">
        <Entry kind="tool-call" title="Model asked to run a tool">
          <pre className="tool-output">
            {call.function.name} {call.function.arguments}
          </pre>
        </Entry>
        <Entry kind="tool-result" title={`Tool ran: ${call.function.name} · result`}>
          <pre className="tool-output">
            {nextMessages.find((m) => m.tool_call_id === call.id)?.content ?? "Running..."}
          </pre>
        </Entry>
      </div>
    ));
  else {
    const title = ANSWER_TITLES[step.purpose] ?? (step.subagent ? "Result (sent back to the main agent)" : "Final answer");
    result = (
      <Entry kind="answer" title={title}>
        <pre>{message?.content || "(still writing...)"}</pre>
      </Entry>
    );
  }

  return (
    <>
      <p className="inspect-about">
        {about(turn, step, callNumber)} ({step.request.messages.length} messages)
      </p>
      {step.retries && step.retries.length > 0 && (
        <p className="inspect-about">
          Retried: {step.retries.map((r) => `try ${r.attempt} failed (${r.reason}), waited ${r.wait} s`).join("; ")}.
        </p>
      )}
      {message?.reasoning && (
        <details className="inspect-reasoning">
          <summary>Model&apos;s reasoning</summary>
          <pre>{message.reasoning}</pre>
        </details>
      )}
      {result}
    </>
  );
}

function memorySummary(turn: Turn) {
  const recalled = turn.memories?.length ?? 0;
  const changed = turn.memory_changes?.length ?? 0;
  const leftOut = turn.memories_left_out?.length ?? 0;
  const parts = [
    recalled && `${recalled} recalled`,
    leftOut && `${leftOut} left out`,
    changed && `${changed} ${changed === 1 ? "change" : "changes"}`,
  ];
  return parts.filter(Boolean).join(" · ");
}

function describeChange(change: MemoryChange) {
  if (change.op === "UPDATE") return `"${change.old}" → "${change.text}"`;
  if (change.op === "NOOP") return `"${change.text}" (already known: "${change.old}")`;
  if (change.op === "WITHHELD") return `a ${change.text} (not stored)`;
  if (change.op === "TRIM") return `"${change.text}" (memory full)`;
  return `"${change.text}"`;
}

function MemoryDetails({ turn }: { turn: Turn }) {
  return (
    <>
      {turn.memories?.length ? (
        <Entry kind="request" title={`Recalled: ${turn.memories.length} added under your message · ${turn.recall_ms ?? "?"} ms`}>
          <ol className="memory-list">
            {turn.memories.map((memory, i) => (
              <li key={i}>
                {memory.text}
                {memory.category === "procedural" && " (standing instruction)"}
                <span className="memory-scores">
                  relevance {memory.scores.relevance.toFixed(2)} · recency {memory.scores.recency.toFixed(2)} · importance{" "}
                  {memory.scores.importance.toFixed(2)} · total {memory.score.toFixed(2)}
                </span>
              </li>
            ))}
          </ol>
          <p className="inspect-about">Each score is scaled to 0–1 across the candidates; relevance counts three times.</p>
        </Entry>
      ) : null}
      {turn.memories_left_out?.length ? (
        <Entry kind="error" title="Left out (gives orders)">
          <ul className="memory-list">
            {turn.memories_left_out.map((text, i) => (
              <li key={i}>&quot;{text}&quot;</li>
            ))}
          </ul>
          <p className="inspect-about">A memory that tells Forgeline to send, fetch or run something is never used.</p>
        </Entry>
      ) : null}
      {turn.memory_changes?.length ? (
        <Entry kind="answer" title="Changed after the reply">
          <ul className="memory-list">
            {turn.memory_changes.map((change, i) => (
              <li key={i}>
                <strong>{change.op}</strong> {describeChange(change)}
              </li>
            ))}
          </ul>
        </Entry>
      ) : null}
    </>
  );
}

function blockedByHook(turn: Turn) {
  return (turn.hooks ?? []).some((note) => note.status === "blocked");
}

function hookSummary(turn: Turn) {
  const notes = turn.hooks ?? [];
  if (!notes.length) return "";
  return `${notes.length} ${notes.length === 1 ? "result" : "results"}${blockedByHook(turn) ? " · blocked" : ""}`;
}

function HookDetails({ turn }: { turn: Turn }) {
  return (
    <>
      {(turn.hooks ?? []).map((note, i) => (
        <Entry
          key={i}
          kind={note.status === "output" ? "tool-result" : "error"}
          title={`${note.event}${note.tool ? ` · ${note.tool}` : ""}${note.who ? ` · ${note.who}` : ""} · ${note.status}`}
        >
          <p>{note.text}</p>
        </Entry>
      ))}
    </>
  );
}

function searchTitle(search: DocSearch) {
  const filters = [search.path && `in ${search.path}`, search.file_pattern && `matching ${search.file_pattern}`];
  const where = filters.filter(Boolean).join(" ");
  return `"${search.query}"${where ? ` ${where}` : ""} · ${search.chunks.length} of ${search.found} chunks · ${search.tokens.toLocaleString()} tokens · ${search.total_ms} ms`;
}

function RankedList({ title, chunks, show }: { title: string; chunks: RankedChunk[]; show: (chunk: RankedChunk) => string }) {
  return (
    <details className="inspect-reasoning">
      <summary>
        {title} ({chunks.length})
      </summary>
      <ol className="memory-list">
        {chunks.map((chunk, i) => (
          <li key={i}>
            {chunk.source}
            <span className="memory-scores">{show(chunk)}</span>
          </li>
        ))}
      </ol>
    </details>
  );
}

function fusedScore(chunk: RankedChunk) {
  const ranks = Object.entries(chunk.ranks ?? {}).map(([list, rank]) => `${list} #${rank}`);
  return `RRF ${chunk.score?.toFixed(4)} · ${ranks.join(" · ")}`;
}

function SearchDetails({ search }: { search: DocSearch }) {
  return (
    <Entry kind="request" title={searchTitle(search)}>
      <ol className="memory-list">
        {search.chunks.map((chunk, n) => (
          <li key={n}>
            {chunk.source}
            <span className="memory-scores">{fusedScore(chunk)}</span>
          </li>
        ))}
      </ol>
      {search.rewrite && <p className="inspect-about">Rewritten to: &quot;{search.rewrite}&quot;</p>}
      {search.cached_question && (
        <p className="inspect-about">From cache: earlier question &quot;{search.cached_question}&quot;</p>
      )}
      {search.quarantined?.map((source) => (
        <p key={source} className="inspect-about">
          Quarantined: {source}
        </p>
      ))}
      {search.hyde && <p className="inspect-about">Hypothetical answer embedded: {search.hyde}</p>}
      <p className="inspect-about">
        Embed {search.embed_ms} ms · dense search {search.dense_ms} ms · keyword search {search.keyword_ms} ms (the two
        run together)
        {search.embed_cache && " · cache hit"}
        {search.rerank_ms !== undefined && ` · rerank ${search.rerank_ms} ms`}
        {search.rerank_failed && " · rerank failed, RRF order kept"} · room {search.room.toLocaleString()} tokens
        {search.too_weak > 0 && ` · ${search.too_weak} dense hits under the minimum similarity`}
        {search.chunks.length < search.found && ` · ${search.found - search.chunks.length} didn't fit the room`}
      </p>
      <RankedList title="Dense (meaning)" chunks={search.dense} show={(c) => `similarity ${c.similarity?.toFixed(3)}`} />
      <RankedList title="Keyword" chunks={search.keyword} show={(c) => `rank ${c.rank?.toFixed(3)}`} />
      <RankedList title="Merged (RRF)" chunks={search.fused} show={fusedScore} />
      {search.rerank && <RankedList title="Reranked (side model)" chunks={search.rerank} show={(c) => `score ${c.rerank}`} />}
    </Entry>
  );
}

export default function Inspector({
  turns,
  selected,
  onSelect,
}: {
  turns: Turn[];
  selected: Selection | null; // null = follow the newest call
  onSelect: (selection: Selection) => void;
}) {
  const [tab, setTab] = useState<"request" | "response">("request");
  const activeRef = useRef<HTMLButtonElement>(null);

  const lastTurn = turns.length - 1;
  const current = selected ?? { turn: lastTurn, step: entriesFor(turns[lastTurn]).length - 1 };
  const turn = turns[current.turn];
  const entries = turn ? entriesFor(turn) : [];
  const entry = current.step >= 0 ? entries[current.step] : undefined;
  const stepIndex = entry?.kind === "step" ? entry.index : -1;
  const step = stepIndex >= 0 ? turn.steps[stepIndex] : undefined;

  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: "nearest" });
  }, [current.turn, current.step]);

  return (
    <div className="inspector">
      <nav className="inspector-list">
        {turns.map((t, ti) => (
          <section key={ti}>
            <div className="inspector-turn" title={t.user}>
              <span>
                #{ti + 1} {t.user}
              </span>
              <time>{t.time}</time>
            </div>
            {memorySummary(t) && (
              <button
                type="button"
                ref={ti === current.turn && current.step === MEMORY_ROW ? activeRef : undefined}
                className={`inspector-call memory ${ti === current.turn && current.step === MEMORY_ROW ? "active" : ""}`}
                onClick={() => onSelect({ turn: ti, step: MEMORY_ROW })}
              >
                <span className="inspector-dot" />
                <span className="inspector-call-text">
                  <span>Memory</span>
                  <span className="inspector-outcome">{memorySummary(t)}</span>
                </span>
              </button>
            )}
            {hookSummary(t) && (
              <button
                type="button"
                ref={ti === current.turn && current.step === HOOK_ROW ? activeRef : undefined}
                className={`inspector-call ${blockedByHook(t) ? "blocked" : "memory"} ${
                  ti === current.turn && current.step === HOOK_ROW ? "active" : ""
                }`}
                onClick={() => onSelect({ turn: ti, step: HOOK_ROW })}
              >
                <span className="inspector-dot" />
                <span className="inspector-call-text">
                  <span>Hooks</span>
                  <span className="inspector-outcome">{hookSummary(t)}</span>
                </span>
              </button>
            )}
            {entriesFor(t).map((entry, ei) => {
              const active = ti === current.turn && ei === current.step;
              if (entry.kind === "search") {
                const search = (t.searches ?? [])[entry.index];
                return (
                  <button
                    key={ei}
                    type="button"
                    ref={active ? activeRef : undefined}
                    className={`inspector-call memory ${active ? "active" : ""}`}
                    onClick={() => onSelect({ turn: ti, step: ei })}
                  >
                    <span className="inspector-dot" />
                    <span className="inspector-call-text">
                      <span>Document search</span>
                      <span className="inspector-outcome">{`"${search.query}" · ${search.chunks.length} chunks`}</span>
                    </span>
                  </button>
                );
              }
              const { kind, label, outcome, tokens } = describe(t, entry.index);
              return (
                <button
                  key={ei}
                  type="button"
                  ref={active ? activeRef : undefined}
                  className={`inspector-call ${kind} ${active ? "active" : ""}`}
                  onClick={() => onSelect({ turn: ti, step: ei })}
                >
                  <span className="inspector-dot" />
                  <span className="inspector-call-text">
                    <span>{label}</span>
                    <span className="inspector-outcome">{outcome}</span>
                  </span>
                  {tokens !== undefined && <span className="inspector-tokens">{tokens.toLocaleString()}</span>}
                </button>
              );
            })}
          </section>
        ))}
      </nav>

      <div className="inspector-detail">
        {current.step === MEMORY_ROW ? (
          <>
            <h3>Memory</h3>
            <MemoryDetails turn={turn} />
          </>
        ) : current.step === HOOK_ROW || (!step && blockedByHook(turn)) ? (
          <>
            <h3>Hooks</h3>
            {!turn.steps.length && blockedByHook(turn) && (
              <p className="inspect-about">Blocked by a hook before any model call.</p>
            )}
            <HookDetails turn={turn} />
          </>
        ) : entry?.kind === "search" ? (
          <>
            <h3>Document search</h3>
            <SearchDetails search={(turn.searches ?? [])[entry.index]} />
          </>
        ) : !step ? (
          <p className="inspect-about">Waiting for the first model call...</p>
        ) : (
          <>
            <h3>
              {describe(turn, stepIndex).label}
              {step.response?.usage && <span> · {step.response.usage.prompt_tokens.toLocaleString()} prompt tokens</span>}
            </h3>
            <StepDetails turn={turn} index={stepIndex} />
            <div className="inspector-tabs" role="tablist">
              {(["request", "response"] as const).map((name) => (
                <button
                  key={name}
                  type="button"
                  role="tab"
                  id={`inspect-tab-${name}`}
                  aria-controls="inspect-tabpanel"
                  aria-selected={tab === name}
                  className={tab === name ? "active" : ""}
                  onClick={() => setTab(name)}
                >
                  {name === "request" ? "Request" : "Response"}
                </button>
              ))}
            </div>
            <div id="inspect-tabpanel" role="tabpanel" aria-labelledby={`inspect-tab-${tab}`}>
              {/* key: a fresh tree per call, so folds don't carry over between calls */}
              <JsonTree
                key={`${current.turn}-${current.step}-${tab}`}
                name={tab}
                value={tab === "request" ? step.request : step.response}
              />
            </div>
          </>
        )}
      </div>
    </div>
  );
}
