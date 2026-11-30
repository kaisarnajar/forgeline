import type { NextConfig } from "next";

// Where the FastAPI backend runs.
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  // Forward API calls to the backend, so the browser only talks to Next.js.
  async rewrites() {
    return [
      { source: "/chat", destination: `${BACKEND_URL}/chat` },
      { source: "/inspect", destination: `${BACKEND_URL}/inspect` },
      { source: "/models", destination: `${BACKEND_URL}/models` },
      { source: "/model", destination: `${BACKEND_URL}/model` },
    ];
  },
};

export default nextConfig;
