import { useRef } from "react";
import { useDismiss } from "./hooks";
import { TokenBreakdown, Usage } from "./types";

// Parts that also appear in Inspect use the same color there.
const PART_COLORS: Record<string, string> = {
  "System prompt": "var(--part-system)",
  "Tool definitions": "var(--part-tools)",
  "Summary of earlier messages": "var(--part-summary)",
  "Your messages": "var(--request)",
  "Model's answers": "var(--part-answers)",
  "Tool calls": "var(--tool-call)",
  "Tool results": "var(--tool-result)",
  Reply: "var(--response)",
};

function partColor(label: string) {
  return PART_COLORS[label] ?? "var(--part-system)";
}

type Props = {
  loading: boolean;
  usage: Usage | null; // the latest call's counts; its total is the chat's size
  replyTokens: number; // exact count for the reply's finished steps
  streamedTokens: number; // estimate for the step still streaming (~1 per piece)
  breakdown: TokenBreakdown | null; // kept after closing, so the panel can fade out
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
};

// The token count just above the chat box, and the breakdown panel it opens.
export default function StatusLine({ loading, usage, replyTokens, streamedTokens, breakdown, open, onToggle, onClose }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  // The line is full width, so its empty rest counts as outside; the count toggles the panel itself.
  useDismiss(open, onClose, (target) =>
    Boolean(ref.current?.contains(target) && target.closest(".token-panel, .status-text")),
  );

  return (
    <div id="status-line" ref={ref}>
      {/* Always rendered so it can fade out. */}
      <div className={`token-panel ${open ? "open" : ""}`}>{breakdown && <Breakdown breakdown={breakdown} />}</div>
      {loading ? (
        <span className="status-text">
          Working… ↓ {(replyTokens + streamedTokens).toLocaleString()} tokens
        </span>
      ) : (
        usage && (
          <button type="button" className="status-text" onClick={onToggle}>
            ↓ {replyTokens.toLocaleString()} tokens · {usage.total_tokens.toLocaleString()} in this chat
          </button>
        )
      )}
    </div>
  );
}

function Breakdown({ breakdown }: { breakdown: TokenBreakdown }) {
  return (
    <>
      <div className="token-panel-title">
        <strong>Tokens in the latest model call</strong>
        {breakdown.total !== undefined && <span>{breakdown.total.toLocaleString()}</span>}
      </div>
      {breakdown.error ? (
        <p>Error: {breakdown.error}</p>
      ) : !breakdown.parts ? (
        <p>Counting...</p>
      ) : (
        <>
          <div className="token-bar">
            {breakdown.parts.map(
              (part) =>
                part.tokens > 0 && (
                  <span
                    key={part.label}
                    title={`${part.label}: ${part.tokens.toLocaleString()}`}
                    style={{ flexGrow: part.tokens, background: partColor(part.label) }}
                  />
                ),
            )}
          </div>
          <table>
            <tbody>
              {breakdown.parts.map((part) => (
                <tr key={part.label}>
                  <td>
                    <span className="token-dot" style={{ background: partColor(part.label) }} />
                    {part.label}
                  </td>
                  <td className="number">{part.tokens.toLocaleString()}</td>
                  <td className="number share">{Math.round((100 * part.tokens) / (breakdown.total || 1))}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}
