// @vitest-environment node
// What the /api forwarder passes on and gives back, with the API replaced by a stand-in.

import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GET, POST } from "@/app/api/[...path]/route";
import { api } from "@/api/client";

type Seen = { url: string; headers: Headers };
let seen: Seen[];

function answering(body: string, headers: Record<string, string>) {
  seen = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    seen.push({ url, headers: new Headers(init.headers) });
    return new Response(body, { status: 200, headers });
  });
}

function asked(path: string[], init: RequestInit = {}) {
  const request = new NextRequest(`http://localhost:3000/api/${path.join("/")}`, init as never);
  return { request, context: { params: Promise.resolve({ path }) } };
}

afterEach(() => vi.unstubAllGlobals());

describe("the /api forwarder", () => {
  it("keeps an answer of the API's from being stored anywhere, unless the API said otherwise", async () => {
    answering('{"tasks": []}', { "content-type": "application/json" });
    const { request, context } = asked(["workspaces", "w-1", "tasks"]);
    const answer = await GET(request, context);
    expect(answer.headers.get("cache-control")).toBe("no-store");

    answering("{}", { "content-type": "application/json", "cache-control": "private, max-age=5" });
    const again = await GET(asked(["health"]).request, asked(["health"]).context);
    expect(again.headers.get("cache-control")).toBe("private, max-age=5");
  });

  it("gives back only the headers it is meant to, and passes on no address a caller wrote", async () => {
    answering("{}", { "content-type": "application/json", "x-internal": "secret", location: "https://elsewhere.example" });
    const { request, context } = asked(["auth", "sign-in"], {
      method: "POST",
      body: "{}",
      headers: { "content-type": "application/json", "x-forwarded-for": "6.6.6.6", "x-gtf-download": "1" },
    });
    const answer = await POST(request, context);
    expect(answer.headers.get("x-internal")).toBeNull();
    expect(answer.headers.get("location")).toBeNull();
    const sent = seen[0]?.headers;
    expect(sent?.get("x-forwarded-for")).toBeNull();
    expect(sent?.get("x-gtf-download")).toBe("1");
  });
});

describe("the size of a request", () => {
  it("refuses one said to be too large, and one that turns out to be, without passing either on", async () => {
    answering("{}", { "content-type": "application/json" });
    const big = new Uint8Array(2 * 1024 * 1024 + 1);
    const said = asked(["auth", "sign-in"], {
      method: "POST",
      body: big,
      headers: { "content-type": "application/json", "content-length": String(big.byteLength) },
    });
    expect((await POST(said.request, said.context)).status).toBe(413);

    const stream = new ReadableStream({
      start(controller) {
        for (let n = 0; n < 40; n++) controller.enqueue(new Uint8Array(65536));
        controller.close();
      },
    });
    const unsaid = asked(["auth", "sign-in"], { method: "POST", body: stream, duplex: "half" } as RequestInit);
    const answer = await POST(unsaid.request, unsaid.context);
    expect(answer.status).toBe(413);
    expect((await answer.json()).error.code).toBe("request_too_large");
    expect(seen).toEqual([]);

    const small = asked(["auth", "sign-in"], { method: "POST", body: '{"email": "a@b.co"}' });
    expect((await POST(small.request, small.context)).status).toBe(200);
    expect(seen).toHaveLength(1);
  });
});

describe("the API client", () => {
  it("encodes a connection's id from the page's address, so that it stays one part of the path", async () => {
    seen = [];
    vi.stubGlobal("fetch", async (url: string) => {
      seen.push({ url, headers: new Headers() });
      return new Response("{}", { status: 200 });
    });
    // What Next gives a page for /w/w-1/connections/c-1%2Fruns%2Fr-1: the slash stays encoded.
    await api.connection("w-1", "c-1/runs/r-1");
    await api.deleteConnection("w-1", "c-1/../../task-sets/s-1").catch(() => undefined);
    await api.cancelBuild("w-1", "c-1", "b-1/../x").catch(() => undefined);
    expect(seen.map((s) => s.url)).toEqual([
      "/api/workspaces/w-1/connections/c-1%2Fruns%2Fr-1",
      "/api/workspaces/w-1/connections/c-1%2F..%2F..%2Ftask-sets%2Fs-1",
      "/api/workspaces/w-1/connections/c-1/builds/b-1%2F..%2Fx/cancel",
    ]);
  });
});
