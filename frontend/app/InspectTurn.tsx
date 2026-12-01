// One user message in the Inspect panel, shown as a timeline of its agent loop:
// what you sent, each model call, the tools the model asked for and their results,
// and the final answer. The raw JSON of each model call is one click away.

import { Fragment, ReactNode } from "react";

type ToolCall = { id: string; function: { name: string; arguments: string } };

type Message = {
  role: string;
  content: string;
  tool_call_id?: string; // on "tool" messages: which tool call this is the result of
};

type ModelResponse = {
  errors?: unknown[];
  choices?: { message: { content: string; reasoning?: string; tool_calls?: ToolCall[] } }[];
  usage?: { prompt_tokens: number } | null;
};

// One model call of the agent loop, as returned by /inspect.
type Step = {
  request: { messages: Message[] };
  response: ModelResponse | null; // null until the model starts replying
  // summary = context compression after the answer;
  // tool_summary = micro compact of an older tool result during the loop
  purpose: "agent" | "summary" | "tool_summary";
};

// One user message and everything its agent loop did, as returned by /inspect.
export type Turn = {
  time: string;
  user: string;
  steps: Step[];
};

// One box in the timeline. "kind" picks its color.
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
        // Tool results go to the model in the next agent call, as "tool" messages.
        // (Summary calls in between don't carry them.)
        const nextMessages =
          turn.steps.slice(i + 1).find((s) => s.purpose === "agent")?.request.messages ?? [];
        // Agent calls are numbered on their own, skipping summary calls.
        const callNumber = turn.steps.slice(0, i + 1).filter((s) => s.purpose === "agent").length;
        const rawJson = (
          <details>
            <summary>Raw JSON</summary>
            <h4>Request</h4>
            <pre>{JSON.stringify(step.request, null, 2)}</pre>
            <h4>Response</h4>
            <pre>{JSON.stringify(step.response, null, 2)}</pre>
          </details>
        );

        // Summary calls: context compression of the whole chat ("summary"), or
        // micro compact of one older tool result ("tool_summary").
        if (step.purpose !== "agent") {
          const isChat = step.purpose === "summary";
          return (
            <Fragment key={i}>
              <Entry
                kind="model"
                title={`${isChat ? "Summary call" : "Tool result summary call"}${tokens ? ` · ${tokens} prompt tokens` : ""}`}
              >
                <p>
                  {isChat
                    ? "The chat got long, so it was sent to the model to be summarized."
                    : `Only the newest tool results are kept in full, so an older one was sent to the model to be summarized.`}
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
                <Entry
                  kind="answer"
                  title={
                    isChat
                      ? "Summary (sent instead of the earlier messages from now on)"
                      : "Summary (sent instead of that tool result from now on)"
                  }
                >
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
              title={`Model call ${callNumber}${tokens ? ` · ${tokens} prompt tokens` : ""}`}
            >
              <p>
                {callNumber === 1
                  ? "Sent the system prompt and your message."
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
              <Entry kind="answer" title="Final answer">
                <pre>{message?.content || "(still writing...)"}</pre>
              </Entry>
            )}
          </Fragment>
        );
      })}
    </ol>
  );
}
