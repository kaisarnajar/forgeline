export type McpServer = {
  name: string;
  status: string; // "connecting", "connected" or "failed"
  error: string;
  transport: string;
  trusted: boolean;
  deferred: boolean;
  tools: string[];
  dropped: string[];
};

export default function McpCards({ servers }: { servers: McpServer[] }) {
  return (
    <ul className="mcp-cards">
      {servers.map((server) => (
        <li key={server.name} className="mcp-card">
          <div className="mcp-card-title">
            <span className={`mcp-dot ${server.status}`} aria-hidden />
            <strong>{server.name}</strong>
            <span className="mcp-status">{server.status}</span>
            <span className="settings-source">{server.transport}</span>
          </div>
          {server.error && <p className="settings-error">{server.error}</p>}
          {server.status === "connected" && (
            <details>
              <summary className="settings-help">
                {server.tools.length} {server.tools.length === 1 ? "tool" : "tools"} ·{" "}
                {server.trusted ? "runs without asking (trusted)" : "asks before each call"} ·{" "}
                {server.deferred ? "loaded by tool_search" : "always loaded"}
              </summary>
              <ul className="mcp-tools">
                {server.tools.map((tool) => (
                  <li key={tool}>{tool.replace(`mcp__${server.name}__`, "")}</li>
                ))}
              </ul>
            </details>
          )}
          {server.dropped.map((tool) => (
            <p key={tool} className="settings-warning">
              Dropped {tool}: its description looked like instructions.
            </p>
          ))}
        </li>
      ))}
    </ul>
  );
}
