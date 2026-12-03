import { Fragment, ReactNode } from "react";

type ToolCall = { id: string; function: { name: string; arguments: string } };

type Message = {
  role: string;
  content: string;
  tool_call_id?: string;
};

type ModelResponse = {
  errors?: unknown[];
  choices?: { message: { content: string; reasoning?: string; tool_calls?: ToolCall[] } }[];
  usage?: { prompt_tokens: number } | null;
};

type Step = {
  request: { messages: Message[] };
  response: ModelResponse | null; // null until the model starts replying
  purpose: "agent" | "summary" | "plan"; // summary = context compression; plan = the planning call
  subagent: number | null; // which sub agent made the call; null for the main agent
};

export type Turn = {
  time: string;
  user: string;
  steps: Step[];
};

function Entry({ kind, title, children }: { kind: string; title: string; children?: ReactNode }) {
  return (
    <li className={`timeline-entry ${kind}`}>
      <div className="timeline-title">{title}</div>
      {children}
    </li>
  );
}

export default function InspectTurn({ turn }: { turn: Turn }) {
  return (
    <ol className="timeline">
      <Entry kind="user" title="You sent">
        <pre>{turn.user}</pre>
      </Entry>

      {turn.steps.map((step, i) => {
        const message = step.response?.choices?.[0]?.message;
        const tokens = step.response?.usage?.prompt_tokens;
        // Each agent (main or sub) has its own calls: numbered on their own, skipping summary/plan.
        const sameAgent = (s: Step) => s.purpose === "agent" && s.subagent === step.subagent;
        // Tool results arrive in the same agent's next call, as "tool" messages.
        const nextMessages = turn.steps.slice(i + 1).find(sameAgent)?.request.messages ?? [];
        const callNumber = turn.steps.slice(0, i + 1).filter(sameAgent).length;
        const agent = step.subagent ? `Sub agent ${step.subagent} · ` : "";
        const rawJson = (
          <details>
            <summary>Raw JSON</summary>
            <h4>Request</h4>
            <pre>{JSON.stringify(step.request, null, 2)}</pre>
            <h4>Response</h4>
            <pre>{JSON.stringify(step.response, null, 2)}</pre>
          </details>
        );

        if (step.purpose === "plan") {
          return (
            <Fragment key={i}>
              <Entry kind="model" title={`Planning call${tokens ? ` · ${tokens} prompt tokens` : ""}`}>
                <p>Your request was sent to the model to split into steps, or to reply NO PLAN if it is small.</p>
                {rawJson}
              </Entry>
              {step.response?.errors ? (
                <Entry kind="error" title="Error">
                  <pre>{JSON.stringify(step.response.errors, null, 2)}</pre>
                </Entry>
              ) : (
                <Entry kind="answer" title="Plan">
                  <pre>{message?.content || "(still writing...)"}</pre>
                </Entry>
              )}
            </Fragment>
          );
        }

        if (step.purpose === "summary") {
          return (
            <Fragment key={i}>
              <Entry kind="model" title={`Summary call${tokens ? ` · ${tokens} prompt tokens` : ""}`}>
                <p>
                  {turn.user === "/compact"
                    ? "You ran /compact, so the whole chat was sent to the model to be summarized."
                    : "The chat was over the token limit, so before sending your message, the " +
                      "earlier messages were sent to the model to be summarized."}
                </p>
                {rawJson}
              </Entry>
              {step.response === null ? (
                <Entry kind="waiting" title="Waiting for the model..." />
              ) : step.response.errors ? (
                <Entry kind="error" title="Error">
                  <pre>{JSON.stringify(step.response.errors, null, 2)}</pre>
                </Entry>
              ) : (
                <Entry kind="answer" title="Summary (sent instead of the earlier messages from now on)">
                  <pre>{message?.content || "(still writing...)"}</pre>
                </Entry>
              )}
            </Fragment>
          );
        }

        return (
          <Fragment key={i}>
            <Entry
              kind="model"
              title={`${agent}Model call ${callNumber}${tokens ? ` · ${tokens} prompt tokens` : ""}`}
            >
              <p>
                {callNumber === 1
                  ? step.subagent
                    ? "Sent the system prompt and its task (a fresh context)."
                    : "Sent the system prompt and your message."
                  : "Sent everything above again, now with the tool results."}{" "}
                ({step.request.messages.length} messages)
              </p>
              {rawJson}
              {message?.reasoning && (
                <details>
                  <summary>Model&apos;s reasoning</summary>
                  <pre>{message.reasoning}</pre>
                </details>
              )}
            </Entry>

            {step.response === null ? (
              <Entry kind="waiting" title="Waiting for the model..." />
            ) : step.response.errors ? (
              <Entry kind="error" title="Error">
                <pre>{JSON.stringify(step.response.errors, null, 2)}</pre>
              </Entry>
            ) : message?.tool_calls?.length ? (
              message.tool_calls.map((call) => {
                const result = nextMessages.find((m) => m.tool_call_id === call.id)?.content;
                return (
                  <Fragment key={call.id}>
                    <Entry kind="tool-call" title="Model asked to run a tool">
                      <pre className="tool-output">
                        {call.function.name} {call.function.arguments}
                      </pre>
                    </Entry>
                    <Entry kind="tool-result" title={`Tool ran: ${call.function.name} · result`}>
                      <pre className="tool-output">{result ?? "Running..."}</pre>
                    </Entry>
                  </Fragment>
                );
              })
            ) : (
              <Entry kind="answer" title={step.subagent ? `Sub agent ${step.subagent} · result (sent back to the main agent)` : "Final answer"}>
                <pre>{message?.content || "(still writing...)"}</pre>
              </Entry>
            )}
          </Fragment>
        );
      })}
    </ol>
  );
}
