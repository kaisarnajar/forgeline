import { useEffect, useRef } from "react";
import { Approval } from "./types";

const MAX_CHARS = 800; // so a whole file never fills the card

function details(argumentsJson: string) {
  try {
    const args = JSON.parse(argumentsJson);
    return Object.entries(args)
      .map(([key, value]) => `${key}: ${typeof value === "string" ? value : JSON.stringify(value)}`)
      .join("\n");
  } catch {
    return argumentsJson;
  }
}

type Props = {
  approvals: Approval[];
  onAnswer: (approval: Approval, allowed: boolean) => void;
};

export default function ApprovalCards({ approvals, onAnswer }: Props) {
  const newest = useRef<HTMLDivElement>(null);
  const newestId = approvals[approvals.length - 1]?.id;

  // The card itself takes focus, not Allow, so a key pressed out of habit can't approve anything.
  useEffect(() => {
    newest.current?.focus();
  }, [newestId]);

  return (
    <div className="approvals">
      {approvals.map((approval) => {
        const text = details(approval.arguments);
        return (
          <div
            key={approval.id}
            ref={approval.id === newestId ? newest : null}
            className="approval-card"
            role="alertdialog"
            aria-labelledby={`approval-${approval.id}`}
            tabIndex={-1}
          >
            <div className="approval-title" id={`approval-${approval.id}`}>
              <span className="approval-badge">Approval needed</span>
              <span>
                <strong>{approval.who || "Forgeline"}</strong> wants to use <code className="approval-tool">{approval.name}</code>
              </span>
            </div>
            <pre>{text.length > MAX_CHARS ? `${text.slice(0, MAX_CHARS)}…` : text}</pre>
            <div className="approval-buttons">
              <button type="button" className="ghost" onClick={() => onAnswer(approval, false)}>
                Deny
              </button>
              <button type="button" onClick={() => onAnswer(approval, true)}>
                Allow
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}
