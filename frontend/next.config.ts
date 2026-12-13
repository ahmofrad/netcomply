import type { NextConfig } from "next";
import path from "node:path";

const nextConfig: NextConfig = {
  output: "standalone",
  // Pin the workspace root so a stray lockfile in a parent directory
  // (e.g. %USERPROFILE%\pnpm-lock.yaml) can't confuse output tracing.
  outputFileTracingRoot: path.join(__dirname),
  // CSP is set per-request in middleware.ts (nonce). Static headers here would
  // fight the nonce policy, so only the non-CSP hardening headers remain.
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "same-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${process.env.NETCOMPLY_API_URL ?? "http://localhost:8000"}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
