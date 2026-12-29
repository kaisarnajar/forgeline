import type { NextConfig } from "next";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

const BACKEND_PATHS = [
  "/chat", "/stop", "/approvals", "/approve", "/suggest", "/compact", "/tokens", "/inspect",
  "/models", "/model", "/jobs", "/worktrees", "/voice",
  "/chats", "/chats/:id", "/chats/:id/pin",
  "/mcp", "/mcp/reconnect", "/hooks", "/settings", "/settings/mcp", "/settings/hooks",
  "/memory/changes", "/memory/events", "/memory/stats", "/memories", "/memories/:id", "/memories/:id/to-agent-md",
  "/documents", "/documents/:name", "/documents/pending/:id", "/index", "/index/status", "/index/log", "/index/files", "/index/chunks", "/feedback", "/feedback/:id/eval",
];

const nextConfig: NextConfig = {
  // The proxy's default 30s cut off replies while the model silently wrote a long tool call.
  // Attached documents go through the proxy; just over the backend's 20 MB, so its own message shows.
  experimental: { proxyTimeout: 10 * 60 * 1000, proxyClientMaxBodySize: "21mb" },
  async headers() {
    return [
      {
        source: "/:path*",
        // No remote image is rendered until a click; https lets those clicked ones load (http is blocked).
        headers: [{ key: "Content-Security-Policy", value: "img-src 'self' data: blob: https:" }],
      },
    ];
  },
  async rewrites() {
    return BACKEND_PATHS.map((path) => ({
      source: path,
      destination: `${BACKEND_URL}${path}`,
    }));
  },
};

export default nextConfig;
