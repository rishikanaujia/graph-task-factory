import type { NextConfig } from "next";

// Requests under /api are forwarded to the API by src/app/api/[...path]/route.ts,
// which reads the API's address when a request arrives. A rewrite here would
// fix that address when the application is built.

// What a page may load and where it may send. Everything is the application's own: its scripts, styles,
// images and fonts are served from its origin, and it talks only to its origin. Inline script and style
// are allowed because the framework writes some into every page; that leaves React's escaping of text as
// the defence against script in text, and this as the limit on what such script could load or reach.
// Not sent in development, where the framework also evaluates code as text.
const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self' 'unsafe-inline'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const config: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          // The application is never shown inside another site's page.
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
          // The application uses none of these, so no page of it may ask for them.
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=(), usb=()" },
          ...(process.env.NODE_ENV === "production"
            ? [{ key: "Content-Security-Policy", value: CONTENT_SECURITY_POLICY }]
            : []),
        ],
      },
    ];
  },
};

export default config;
