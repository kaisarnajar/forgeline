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
  return (
    <div className="approvals">
      {approvals.map((approval) => {
        const text = details(approval.arguments);
        return (
          <div key={approval.id} className="approval-card">
            <div className="approval-title">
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
