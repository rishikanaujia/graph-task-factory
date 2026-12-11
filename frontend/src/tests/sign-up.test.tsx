// Signing up, a forgotten password and opening a link sent by email (slice R16), with the API replaced.

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import EmailLink from "@/app/email-link/page";
import ForgotPassword from "@/app/forgot-password/page";
import SignUp from "@/app/sign-up/page";
import { SessionProvider } from "@/components/session";

const router = { replace: vi.fn(), push: vi.fn() };

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => ({}),
  useSelectedLayoutSegments: () => [],
}));

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer>;
let calls: { method: string; path: string; body?: unknown }[];

const ASKED = { message: "If that address can be used, a link has been sent to it. It can be used for 60 minutes." };
const NIA = { id: "u-2", email: "nia@example.com", name: "Nia" };

function answer(status: number, body?: unknown): Answer {
  return { status, body };
}

function failure(status: number, code: string, message: string): Answer {
  return answer(status, { error: { code, message } });
}

beforeEach(() => {
  router.replace.mockReset();
  calls = [];
  answers = { "GET /api/me": failure(401, "not_signed_in", "Sign in to continue.") };
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    calls.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(JSON.stringify(found.body), { status: found.status });
  });
});

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

describe("signing up", () => {
  it("sends the name and address and says only what the API said", async () => {
    answers["POST /api/auth/sign-up"] = answer(202, ASKED);
    open(<SignUp />);
    await userEvent.type(screen.getByLabelText("Your name"), "Nia");
    await userEvent.type(screen.getByLabelText("Email address"), "nia@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send me a link" }));
    expect(await screen.findByRole("status")).toHaveTextContent(ASKED.message);
    expect(calls.find((c) => c.path === "/api/auth/sign-up")?.body).toEqual({ email: "nia@example.com", name: "Nia" });
    expect(screen.queryByLabelText("Email address")).not.toBeInTheDocument();
  });

  it("shows why it was refused", async () => {
    answers["POST /api/auth/sign-up"] = failure(429, "too_many_attempts", "Too many failed attempts.");
    open(<SignUp />);
    await userEvent.type(screen.getByLabelText("Your name"), "Nia");
    await userEvent.type(screen.getByLabelText("Email address"), "nia@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send me a link" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many failed attempts.");
  });
});

describe("a forgotten password", () => {
  it("sends the address and says only what the API said", async () => {
    answers["POST /api/auth/forgot"] = answer(202, ASKED);
    open(<ForgotPassword />);
    await userEvent.type(screen.getByLabelText("Email address"), "nia@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send me a link" }));
    expect(await screen.findByRole("status")).toHaveTextContent(ASKED.message);
    expect(calls.find((c) => c.path === "/api/auth/forgot")?.body).toEqual({ email: "nia@example.com" });
  });
});

describe("opening a link", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/email-link#the-token");
  });

  it("takes the token out of the address, sends it only in a body, and signs up into the new workspace", async () => {
    answers["POST /api/auth/link/look"] = answer(200, { kind: "sign_up", email: "nia@example.com", expires_at: "x" });
    answers["POST /api/auth/link/use"] = answer(200, { user: NIA, workspace_id: "w-9" });
    open(<EmailLink />);
    expect(await screen.findByRole("heading", { name: "Finish signing up" })).toBeInTheDocument();
    expect(window.location.hash).toBe("");
    await userEvent.type(screen.getByLabelText("Choose a password"), "a long enough password");
    await userEvent.type(screen.getByLabelText("The same again"), "a long enough password");
    answers["GET /api/me"] = answer(200, { user: NIA, workspaces: [] });
    await userEvent.click(screen.getByRole("button", { name: "Create my account" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/w/w-9"));
    expect(calls.find((c) => c.path === "/api/auth/link/use")?.body).toEqual({
      token: "the-token",
      password: "a long enough password",
    });
    expect(calls.every((c) => !c.path.includes("the-token"))).toBe(true);
  });

  it("chooses a new password and goes to the front door", async () => {
    answers["POST /api/auth/link/look"] = answer(200, { kind: "reset", email: "nia@example.com", expires_at: "x" });
    answers["POST /api/auth/link/use"] = answer(200, { user: NIA, workspace_id: null });
    open(<EmailLink />);
    await userEvent.type(await screen.findByLabelText("New password"), "a long enough password");
    await userEvent.type(screen.getByLabelText("The same again"), "a long enough password");
    answers["GET /api/me"] = answer(200, { user: NIA, workspaces: [] });
    await userEvent.click(screen.getByRole("button", { name: "Save and sign in" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
  });

  it("refuses two passwords that differ without asking the API", async () => {
    answers["POST /api/auth/link/look"] = answer(200, { kind: "reset", email: "nia@example.com", expires_at: "x" });
    open(<EmailLink />);
    await userEvent.type(await screen.findByLabelText("New password"), "a long enough password");
    await userEvent.type(screen.getByLabelText("The same again"), "another long password");
    await userEvent.click(screen.getByRole("button", { name: "Save and sign in" }));
    expect(screen.getByRole("alert")).toHaveTextContent("The two passwords differ.");
    expect(calls.some((c) => c.path === "/api/auth/link/use")).toBe(false);
  });

  it("says when the link cannot be used", async () => {
    answers["POST /api/auth/link/look"] = failure(404, "link_unusable", "This link cannot be used. Ask for another.");
    open(<EmailLink />);
    expect(await screen.findByRole("alert")).toHaveTextContent("This link cannot be used. Ask for another.");
  });

  it("says when the address holds no link", async () => {
    window.history.replaceState(null, "", "/email-link");
    open(<EmailLink />);
    expect(await screen.findByRole("alert")).toHaveTextContent("This address has no link in it.");
  });
});
