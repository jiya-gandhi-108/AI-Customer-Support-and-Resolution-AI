import type { NextConfig } from "next";

// The browser talks to the API through this same-origin proxy, so the refresh-token cookie can be
// httpOnly + SameSite=Lax and no CORS is involved. In Docker, API_INTERNAL_URL points at the api service.
// Render's service reference gives "host:port" without a scheme; add one when missing.
const rawApi = process.env.API_INTERNAL_URL ?? "http://localhost:8000";
const API_INTERNAL_URL = /^https?:\/\//.test(rawApi) ? rawApi.replace(/\/$/, "") : `http://${rawApi}`;

const isDev = process.env.NODE_ENV !== "production";

// Dashboard CSP: same-origin only (the API is proxied), no plugins, no framing by other sites.
// Inline scripts are needed by Next.js without nonces (prerendered pages can't carry per-request nonces).
const csp = (frameAncestors: string) =>
  [
    "default-src 'self'",
    `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' blob: data: https:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "frame-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    `frame-ancestors ${frameAncestors}`,
  ].join("; ");

const common = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
];

const nextConfig: NextConfig = {
  poweredByHeader: false,
  async headers() {
    return [
      { source: "/:path*", headers: [...common, { key: "X-Frame-Options", value: "DENY" }, { key: "Content-Security-Policy", value: csp("'none'") }] },
      // The dashboard embeds the widget preview in an iframe (same origin only).
      { source: "/widget-preview.html", headers: [...common, { key: "X-Frame-Options", value: "SAMEORIGIN" }, { key: "Content-Security-Policy", value: csp("'self'") }] },
      // The widget script is loaded by customers' websites.
      {
        source: "/widget.js",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Cross-Origin-Resource-Policy", value: "cross-origin" },
          { key: "Cache-Control", value: "public, max-age=300, stale-while-revalidate=86400" },
        ],
      },
    ];
  },
  output: "standalone",
  cacheComponents: true,
  partialPrefetching: true,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_INTERNAL_URL}/api/:path*` }];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
