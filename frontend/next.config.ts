import type { NextConfig } from "next";
import path from "node:path";

const isGithubPages = process.env.GITHUB_PAGES === "true" || process.env.GITHUB_ACTIONS === "true";
const BACKEND_URL = process.env.JARVIS_BACKEND_URL ?? "http://127.0.0.1:8000";

const rawAllowedOrigins = process.env.JARVIS_ALLOWED_DEV_ORIGINS || "";
const allowedDevOrigins = [
  "localhost",
  "127.0.0.1",
  ...rawAllowedOrigins.split(",").map((o) => o.trim()).filter(Boolean),
];

const nextConfig: NextConfig = {
  // Static export ONLY for GitHub Pages CI/CD
  output: isGithubPages ? "export" : undefined,
  trailingSlash: isGithubPages ? true : undefined,
  basePath: isGithubPages ? "/Jarvis" : "",
  assetPrefix: isGithubPages ? "/Jarvis/" : undefined,
  env: {
    NEXT_PUBLIC_BASE_PATH: isGithubPages ? "/Jarvis" : "",
  },
  images: {
    unoptimized: true,
  },
  allowedDevOrigins,
  ...(isGithubPages
    ? {}
    : {
        async headers() {
          return [
            {
              source: "/:path*",
              headers: [
                { key: "X-Content-Type-Options", value: "nosniff" },
                { key: "X-Frame-Options", value: "DENY" },
                { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
                { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
                { key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" },
                {
                  key: "Content-Security-Policy",
                  value: "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; font-src 'self' data:; connect-src 'self' http://127.0.0.1:8000 http://localhost:8000 https: wss: ws:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
                },
              ],
            },
          ];
        },
        async rewrites() {
          return [
            { source: "/api/:path*", destination: `${BACKEND_URL}/api/:path*` },
            { source: "/auth/:path*", destination: `${BACKEND_URL}/auth/:path*` },
            { source: "/health", destination: `${BACKEND_URL}/health` },
            { source: "/chat/:path*", destination: `${BACKEND_URL}/chat/:path*` },
            { source: "/modules/:path*", destination: `${BACKEND_URL}/modules/:path*` },
            { source: "/reset", destination: `${BACKEND_URL}/reset` },
            { source: "/overview/:path*", destination: `${BACKEND_URL}/overview/:path*` },
            { source: "/budget/:path*", destination: `${BACKEND_URL}/budget/:path*` },
            { source: "/assignments/:path*", destination: `${BACKEND_URL}/assignments/:path*` },
            { source: "/events/:path*", destination: `${BACKEND_URL}/events/:path*` },
            { source: "/recovery/:path*", destination: `${BACKEND_URL}/recovery/:path*` },
            { source: "/activity-logs/:path*", destination: `${BACKEND_URL}/activity-logs/:path*` },
            { source: "/productivity/:path*", destination: `${BACKEND_URL}/productivity/:path*` },
            { source: "/profile", destination: `${BACKEND_URL}/profile` },
            { source: "/profile/:path*", destination: `${BACKEND_URL}/profile/:path*` },
          ];
        },
      }),
  turbopack: {
    root: path.resolve(__dirname),
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
