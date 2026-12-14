import type { NextConfig } from "next";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  // The proxy's default 30s cut off replies while the model silently wrote a long tool call.
  // Attached documents go through the proxy; just over the backend's 20 MB, so its own message shows.
  experimental: { proxyTimeout: 10 * 60 * 1000, proxyClientMaxBodySize: "21mb" },
  async rewrites() {
    return ["/chat", "/inspect", "/compact", "/tokens", "/models", "/model", "/jobs", "/chats", "/chats/:id", "/chats/:id/pin", "/worktrees", "/mcp", "/mcp/reconnect", "/hooks", "/settings", "/settings/mcp", "/settings/hooks", "/stop", "/suggest", "/approvals", "/approve", "/memory/changes", "/memory/events", "/memory/stats", "/memories", "/memories/:id", "/memories/:id/to-agent-md", "/documents"].map((path) => ({
      source: path,
      destination: `${BACKEND_URL}${path}`,
    }));
  },
};

export default nextConfig;
