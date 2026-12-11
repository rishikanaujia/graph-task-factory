// The frame and sign-in, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Start from "@/app/page";
import SignIn from "@/app/sign-in/page";
import SectionPage from "@/app/w/[workspaceId]/[section]/page";
import { SECTIONS } from "@/lib/sections";
import WorkspaceLayout from "@/app/w/[workspaceId]/layout";
import Home from "@/app/w/[workspaceId]/page";
import { SessionProvider } from "@/components/session";

const router = { replace: vi.fn(), push: vi.fn() };
let params: Record<string, string> = {};
let segment: string | null = null;

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => params,
  useSelectedLayoutSegment: () => segment,
}));

const ADA = { id: "u-1", email: "ada@example.com", name: "Ada Lovelace" };
const ANALYTICS = { id: "w-1", name: "Analytics", role: "editor" };
const FINANCE = { id: "w-2", name: "Finance", role: "viewer" };

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer>;
let calls: { method: string; path: string; body?: unknown; credentials?: string }[];

function answer(status: number, body?: unknown): Answer {
  return { status, body };
}

function failure(status: number, code: string, message: string): Answer {
  return answer(status, { error: { code, message } });
}

beforeEach(() => {
  router.replace.mockReset();
  router.push.mockReset();
  params = {};
  segment = null;
  calls = [];
  answers = {
    "GET /api/me": answer(200, { user: ADA, workspaces: [ANALYTICS, FINANCE] }),
    "GET /api/workspaces/w-1/connections": answer(200, { connections: [] }),
  };
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    calls.push({
      method,
      path,
      body: init.body ? JSON.parse(init.body as string) : undefined,
      credentials: init.credentials,
    });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(found.status === 204 ? null : JSON.stringify(found.body), { status: found.status });
  });
});

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

function workspace(page: React.ReactNode = <Home />) {
  return open(<WorkspaceLayout>{page}</WorkspaceLayout>);
}

describe("signing in", () => {
  beforeEach(() => {
    answers["GET /api/me"] = failure(401, "not_signed_in", "Sign in to continue.");
  });

  it("sends the email address and password to the API and goes to the front door", async () => {
    answers["POST /api/auth/sign-in"] = answer(200, { user: ADA });
    open(<SignIn />);
    await userEvent.type(screen.getByLabelText("Email address"), "ada@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "a long enough password");
    answers["GET /api/me"] = answer(200, { user: ADA, workspaces: [ANALYTICS] });
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
    const sent = calls.find((c) => c.path === "/api/auth/sign-in");
    expect(sent).toEqual({
      method: "POST",
      path: "/api/auth/sign-in",
      body: { email: "ada@example.com", password: "a long enough password" },
      credentials: "same-origin",
    });
  });

  it("shows the API's sentence when sign-in fails, clears the password and stays", async () => {
    answers["POST /api/auth/sign-in"] = failure(
      401,
      "sign_in_failed",
      "That email address and password do not match an account.",
    );
    open(<SignIn />);
    await userEvent.type(screen.getByLabelText("Email address"), "ada@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "not the password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "That email address and password do not match an account.",
    );
    expect(screen.getByLabelText("Password")).toHaveValue("");
    expect(screen.getByLabelText("Email address")).toHaveValue("ada@example.com");
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("says so when the server cannot be reached", async () => {
    open(<SignIn />);
    await userEvent.type(screen.getByLabelText("Email address"), "ada@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "a long enough password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("could not reach its server");
  });

  it("keeps the password out of the page's address and in a password field", () => {
    open(<SignIn />);
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password");
    expect(screen.getByLabelText("Password")).toHaveAttribute("autocomplete", "current-password");
  });
});

describe("the front door", () => {
  it("sends a signed-in person to their first workspace", async () => {
    open(<Start />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/w/w-1"));
  });

  it("sends anyone else to sign in", async () => {
    answers["GET /api/me"] = failure(401, "not_signed_in", "Sign in to continue.");
    open(<Start />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/sign-in"));
  });

  it("tells a person with no workspace who to ask", async () => {
    answers["GET /api/me"] = answer(200, { user: ADA, workspaces: [] });
    open(<Start />);
    expect(await screen.findByText(/You are not in a workspace yet/)).toBeInTheDocument();
    expect(screen.getByText(/add ada@example.com to one/)).toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("does not send anyone to sign in because the server could not be reached", async () => {
    answers["GET /api/me"] = answer(502, undefined);
    open(<Start />);
    expect(await screen.findByText("The application could not be reached")).toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();
  });
});

describe("the frame", () => {
  beforeEach(() => {
    params = { workspaceId: "w-1" };
  });

  it("shows a member their workspace, every section and their role", async () => {
    segment = "runs";
    workspace();
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const links = within(nav).getAllByRole("link");
    expect(links.map((l) => [l.getAttribute("aria-label"), l.getAttribute("href")])).toEqual([
      ["Connections", "/w/w-1/connections"],
      ["Graph", "/w/w-1/graph"],
      ["Runs", "/w/w-1/runs"],
      ["Tasks", "/w/w-1/tasks"],
      ["Evaluations", "/w/w-1/evaluations"],
      ["Settings", "/w/w-1/settings"],
    ]);
    expect(within(nav).getByRole("link", { name: "Runs" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Graph" })).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("heading", { name: "Analytics" })).toBeInTheDocument();
    expect(screen.getByText(/change connections, runs and tasks/)).toBeInTheDocument();
    expect(await screen.findByText(/No database is connected yet\./)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Account" }));
    expect(screen.getByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.getByText("ada@example.com")).toBeInTheDocument();
    expect(screen.getByText("editor")).toBeInTheDocument();
  });

  it("switches workspace", async () => {
    workspace();
    await userEvent.selectOptions(await screen.findByLabelText("Workspace"), "Finance");
    expect(router.push).toHaveBeenCalledWith("/w/w-2");
  });

  it("signs out on the server and sends the person to sign in", async () => {
    answers["POST /api/auth/sign-out"] = answer(204);
    workspace();
    await userEvent.click(await screen.findByRole("button", { name: "Account" }));
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/sign-in"));
    expect(calls.some((c) => c.method === "POST" && c.path === "/api/auth/sign-out")).toBe(true);
    expect(screen.queryByText("Analytics")).not.toBeInTheDocument();
  });

  it("shows nothing of a workspace to someone who is not signed in", async () => {
    answers["GET /api/me"] = failure(401, "not_signed_in", "Sign in to continue.");
    workspace();
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/sign-in"));
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
  });

  it("says not found for a workspace the person is not a member of", async () => {
    params = { workspaceId: "w-someone-elses" };
    workspace();
    expect(await screen.findByRole("heading", { name: "Not found" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
  });

  it("shows text from the server as text", async () => {
    const markup = '<img src=x onerror="alert(1)">';
    answers["GET /api/me"] = answer(200, {
      user: { ...ADA, name: markup },
      workspaces: [{ ...ANALYTICS, name: markup }],
    });
    const { container } = workspace();
    expect(await screen.findByRole("heading", { name: markup })).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });

  it("announces no section as coming once every one is built, and says not found for one that does not exist", async () => {
    // Every section has pages of its own now; none is announced as arriving with a later slice.
    expect(SECTIONS.filter((section) => section.arrives)).toEqual([]);
    params = { workspaceId: "w-1", section: "connections" };
    const built = workspace(<SectionPage />);
    expect(await screen.findByRole("heading", { name: "Not found" })).toBeInTheDocument();
    built.unmount();

    params = { workspaceId: "w-1", section: "nothing" };
    workspace(<SectionPage />);
    expect(await screen.findByRole("heading", { name: "Not found" })).toBeInTheDocument();
  });
});
