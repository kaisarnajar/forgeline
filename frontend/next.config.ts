import type { NextConfig } from "next";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  // The proxy's default 30s cut off replies while the model silently wrote a long tool call.
  experimental: { proxyTimeout: 10 * 60 * 1000 },
  // Proxy API calls so the browser only talks to Next.js.
  async rewrites() {
    return ["/chat", "/inspect", "/compact", "/tokens", "/models", "/model", "/jobs", "/chats", "/chats/:id", "/chats/:id/pin", "/worktrees", "/stop"].map((path) => ({
      source: path,
      destination: `${BACKEND_URL}${path}`,
    }));
  },
};

export default nextConfig;
