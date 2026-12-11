// Forwards everything under /api to the API.
//
// The browser talks only to this application's own origin, so the session
// cookie is first-party and the API is never reachable from a browser
// directly. The API's address is read when a request arrives (GTF_API_URL),
// not when the application is built, so one build runs anywhere.
//
// Only what the API needs is passed on. The caller's address comes from
// server.mjs, which takes it from the connection and puts it in a header of
// its own; it is sent to the API as the one entry of X-Forwarded-For, and the
// API is told it is behind one proxy (GTF_FORWARDED_HOPS=1). An
// X-Forwarded-For written by a caller is never passed on.

import type { NextRequest } from "next/server";
import { CALLER_HEADER } from "../../../../caller-address.mjs";

export const dynamic = "force-dynamic";

// x-gtf-download: the application's own mark on a download it asks for; a link from another site cannot set it.
const PASSED_ON = ["accept", "content-type", "cookie", "origin", "user-agent", "x-gtf-download"];
// content-disposition: a download says it is a file to keep, and what to call it.
const RETURNED = ["content-type", "set-cookie", "cache-control", "content-disposition"];

// The largest body passed on to the API, which refuses anything larger too. Read no further than this:
// a body is otherwise held whole in memory before it is sent on.
const MAX_REQUEST_BYTES = 2 * 1024 * 1024;

function tooLarge(): Response {
  return Response.json(
    { error: { code: "request_too_large", message: "The request is larger than this application accepts." } },
    { status: 413 },
  );
}

/** The body, or null when it is larger than the bound. */
async function bounded(request: Request): Promise<ArrayBuffer | null> {
  const said = request.headers.get("content-length");
  if (said !== null && (!/^\d+$/.test(said) || Number(said) > MAX_REQUEST_BYTES)) return null;
  if (!request.body) return new ArrayBuffer(0);
  const reader = request.body.getReader();
  const parts: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > MAX_REQUEST_BYTES) {
      await reader.cancel();
      return null;
    }
    parts.push(value);
  }
  const whole = new Uint8Array(total);
  let at = 0;
  for (const part of parts) {
    whole.set(part, at);
    at += part.byteLength;
  }
  return whole.buffer;
}

function apiBase(): string {
  return (process.env.GTF_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
}


async function forward(request: NextRequest, context: { params: Promise<{ path: string[] }> }): Promise<Response> {
  const { path } = await context.params;
  const target = `${apiBase()}/api/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`;
  const headers = new Headers();
  for (const name of PASSED_ON) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const address = request.headers.get(CALLER_HEADER);
  if (address) headers.set("x-forwarded-for", address);
  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  const body = hasBody ? await bounded(request) : undefined;
  if (body === null) return tooLarge();
  let answer: Response;
  try {
    answer = await fetch(target, {
      method: request.method,
      headers,
      body,
      redirect: "manual",
      cache: "no-store",
    });
  } catch {
    // The same form as the API's own errors, so the application handles one shape.
    return Response.json(
      { error: { code: "unreachable", message: "The application could not reach its server. Try again shortly." } },
      { status: 502 },
    );
  }
  const returned = new Headers();
  for (const name of RETURNED) {
    if (name === "set-cookie") {
      for (const cookie of answer.headers.getSetCookie()) returned.append(name, cookie);
    } else {
      const value = answer.headers.get(name);
      if (value) returned.set(name, value);
    }
  }
  // An answer of the API's holds a workspace's data. Unless the API said otherwise, nothing keeps a copy:
  // not the browser, and not anything between it and here.
  if (!returned.has("cache-control")) returned.set("cache-control", "no-store");
  return new Response(answer.status === 204 || answer.status === 304 ? null : answer.body, {
    status: answer.status,
    headers: returned,
  });
}

export { forward as DELETE, forward as GET, forward as PATCH, forward as POST, forward as PUT };
