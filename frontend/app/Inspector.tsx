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
  purpose: "agent" | "summary" | "plan" | "safety" | "suggestion"; // summary = compaction; safety = the check on each new message
  subagent: number | string | null; // sub agent number or teammate name; null for the main agent
};

export type Turn = {
  time: string;
  user: string;
  steps: Step[];
};

export type Selection = { turn: number; step: number };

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

function describe(turn: Turn, i: number) {
  const step = turn.steps[i];
  const message = step.response?.choices?.[0]?.message;
  const sameAgent = (s: Step) => s.purpose === "agent" && s.subagent === step.subagent;
  const callNumber = turn.steps.slice(0, i + 1).filter(sameAgent).length;

  const kind = step.purpose !== "agent" ? step.purpose : step.subagent ? "sub" : "main";
  const label =
    step.purpose === "plan"
      ? "Planning call"
      : step.purpose === "safety"
      ? "Safety check"
      : step.purpose === "summary"
        ? "Summary call"
      : step.purpose === "suggestion"
        ? "Suggestion call"
        : `${agentName(step.subagent)}Model call ${callNumber}`;
  const outcome =
    step.response === null
      ? "waiting…"
      : step.response.errors
        ? "error"
        : message?.tool_calls?.length
          ? `→ ${message.tool_calls.map((call) => call.function.name).join(", ")}`
          : step.purpose === "plan"
            ? message?.content.trim() === "NO PLAN" ? "→ no plan" : "→ plan"
            : step.purpose === "safety"
            ? (!message?.content.trim() && step.response.choices?.[0]?.finish_reason) || message?.content.trim().toUpperCase().startsWith("UNSAFE") ? "→ refused" : "→ safe"
            : step.purpose === "summary"
              ? "→ summary"
            : step.purpose === "suggestion"
              ? "→ next prompt"
              : step.subagent
                ? "→ result"
                : "→ answer";
  return { kind, label, outcome, callNumber, tokens: step.response?.usage?.prompt_tokens };
}

function StepDetails({ turn, index }: { turn: Turn; index: number }) {
  const step = turn.steps[index];
  const message = step.response?.choices?.[0]?.message;
  const { callNumber } = describe(turn, index);
  const sameAgent = (s: Step) => s.purpose === "agent" && s.subagent === step.subagent;
  // Tool results arrive in the same agent's next call, as "tool" messages.
  const nextMessages = turn.steps.slice(index + 1).find(sameAgent)?.request.messages ?? [];

  const about =
    step.purpose === "plan"
      ? "Your request was sent to the model to split into steps, or to reply NO PLAN if it is small."
      : step.purpose === "safety"
      ? "Your message was first checked for harmful requests: SAFE carries on, UNSAFE is refused."
      : step.purpose === "suggestion"
        ? "After the reply, the latest messages were sent so the model could guess your next prompt."
      : step.purpose === "summary"
        ? turn.user === "/compact"
          ? "You ran /compact, so the whole chat was sent to the model to be summarized."
          : "The chat was over the token limit, so the earlier messages were summarized first."
        : callNumber > 1
          ? "Sent everything before again, now with the tool results."
          : typeof step.subagent === "string"
            ? "Sent the teammate's history and its new assignment."
            : step.subagent
            ? "Sent the system prompt and its task (a fresh context)."
            : "Sent the system prompt and your message.";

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
    const title =
      step.purpose === "plan"
        ? "Plan"
        : step.purpose === "safety"
        ? "Verdict"
        : step.purpose === "summary"
          ? "Summary (sent instead of the earlier messages from now on)"
        : step.purpose === "suggestion"
          ? "Suggested next prompt (shown in the input box)"
          : step.subagent
            ? "Result (sent back to the main agent)"
            : "Final answer";
    result = (
      <Entry kind="answer" title={title}>
        <pre>{message?.content || "(still writing...)"}</pre>
      </Entry>
    );
  }

  return (
    <>
      <p className="inspect-about">
        {about} ({step.request.messages.length} messages)
      </p>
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
  const current = selected ?? { turn: lastTurn, step: turns[lastTurn].steps.length - 1 };
  const turn = turns[current.turn];
  const step = turn?.steps[current.step];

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
            {t.steps.map((_, si) => {
              const { kind, label, outcome, tokens } = describe(t, si);
              const active = ti === current.turn && si === current.step;
              return (
                <button
                  key={si}
                  type="button"
                  ref={active ? activeRef : undefined}
                  className={`inspector-call ${kind} ${active ? "active" : ""}`}
                  onClick={() => onSelect({ turn: ti, step: si })}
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
        {!step ? (
          <p className="inspect-about">Waiting for the first model call...</p>
        ) : (
          <>
            <h3>
              {describe(turn, current.step).label}
              {step.response?.usage && <span> · {step.response.usage.prompt_tokens.toLocaleString()} prompt tokens</span>}
            </h3>
            <StepDetails turn={turn} index={current.step} />
            <div className="inspector-tabs" role="tablist">
              {(["request", "response"] as const).map((name) => (
                <button
                  key={name}
                  type="button"
                  role="tab"
                  aria-selected={tab === name}
                  className={tab === name ? "active" : ""}
                  onClick={() => setTab(name)}
                >
                  {name === "request" ? "Request" : "Response"}
                </button>
              ))}
            </div>
            {/* key: a fresh tree per call, so folds don't carry over between calls */}
            <JsonTree
              key={`${current.turn}-${current.step}-${tab}`}
              name={tab}
              value={tab === "request" ? step.request : step.response}
            />
          </>
        )}
      </div>
    </div>
  );
}
