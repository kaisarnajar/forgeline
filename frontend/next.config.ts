import type { NextConfig } from "next";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  // Proxy API calls so the browser only talks to Next.js.
  async rewrites() {
    return ["/chat", "/inspect", "/compact", "/tokens", "/models", "/model"].map((path) => ({
      source: path,
      destination: `${BACKEND_URL}${path}`,
    }));
  },
};

export default nextConfig;
