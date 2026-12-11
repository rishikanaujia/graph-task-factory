// The frame and sign-in, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Start from "@/app/page";
import SignIn from "@/app/sign-in/page";
import SectionPage from "@/app/w/[workspaceId]/[section]/page";
import { SECTIONS, sectionOf } from "@/lib/sections";
import WorkspaceLayout from "@/app/w/[workspaceId]/layout";
import Home from "@/app/w/[workspaceId]/page";
import { SessionProvider } from "@/components/session";

const router = { replace: vi.fn(), push: vi.fn() };
let params: Record<string, string> = {};
let segment: string | null = null;

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => params,
  useSelectedLayoutSegments: () => (segment ? [segment] : []),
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

describe("a workspace's home", () => {
  beforeEach(() => {
    params = { workspaceId: "w-1" };
  });

  const CONNECTION = { id: "c-1", name: "Shop", graph: null };
  const TASKS = {
    tasks: [],
    total: 7,
    counts: { approved: 3, waiting: 4, rejected: 0 },
    data_counts: { answers: 6, stale: 1, not_checked: 0 },
  };

  it("shows each figure from the routes that already exist, and asks for one task to read the counts", async () => {
    answers["GET /api/workspaces/w-1/connections"] = answer(200, { connections: [CONNECTION] });
    answers["GET /api/workspaces/w-1/tasks?limit=1"] = answer(200, TASKS);
    answers["GET /api/workspaces/w-1/runs"] = answer(200, { runs: [] });
    answers["GET /api/workspaces/w-1/evaluations"] = answer(200, { evaluations: [] });
    workspace();

    const tasks = await screen.findByRole("link", { name: /^Accepted tasks/ });
    await waitFor(() => expect(tasks).toHaveTextContent("7"));
    expect(tasks).toHaveTextContent("3 approved · 4 waiting for review");
    expect(screen.getByRole("link", { name: /Connections.*0 with a graph/ })).toHaveTextContent("1");
    expect(screen.getByText(/One task is stale/)).toBeInTheDocument();
    expect(screen.getByText("No run has been started yet.")).toBeInTheDocument();
    // One connection and no graph: the next step is to build it, on that connection's page.
    expect(screen.getByRole("link", { name: "Build a graph" })).toHaveAttribute("href", "/w/w-1/connections/c-1");
  });

  it("shows a figure that could not be read as unknown, never as 0", async () => {
    answers["GET /api/workspaces/w-1/tasks?limit=1"] = failure(500, "internal", "Something went wrong.");
    answers["GET /api/workspaces/w-1/runs"] = answer(200, { runs: [] });
    answers["GET /api/workspaces/w-1/evaluations"] = answer(200, { evaluations: [] });
    workspace();

    const tasks = await screen.findByRole("link", { name: /^Accepted tasks/ });
    await waitFor(() => expect(tasks).toHaveTextContent("unknown"));
    expect(tasks).not.toHaveTextContent("0");
    expect(screen.getByText("The tasks could not be read.")).toBeInTheDocument();
  });

  it("offers a viewer no step to take", async () => {
    answers["GET /api/me"] = answer(200, { user: ADA, workspaces: [{ ...ANALYTICS, role: "viewer" }] });
    const { container } = workspace();
    expect(await screen.findByText(/change nothing/)).toBeInTheDocument();
    // The steps are still listed, to read; the button that takes the next one is not there.
    expect(screen.getByRole("link", { name: "Add a connection" })).toHaveClass("step-title");
    expect(container.querySelector("a.primary")).toBeNull();
  });
});

describe("the section a page belongs to", () => {
  it("is the first part of its path, except a connection's graph and runs, which are Graph and Runs", () => {
    expect(sectionOf([])).toBeUndefined();
    expect(sectionOf(["tasks", "t-1"])).toBe("tasks");
    expect(sectionOf(["connections"])).toBe("connections");
    expect(sectionOf(["connections", "c-1"])).toBe("connections");
    expect(sectionOf(["connections", "c-1", "scope"])).toBe("connections");
    expect(sectionOf(["connections", "c-1", "graph", "joins"])).toBe("graph");
    expect(sectionOf(["connections", "c-1", "runs", "r-1"])).toBe("runs");
  });
});

describe("what the sign-in page offers", () => {
  beforeEach(() => {
    answers["GET /api/me"] = failure(401, "not_signed_in", "Sign in to continue.");
  });

  it("offers nothing beside signing in when the installation offers nothing", async () => {
    answers["GET /api/auth/options"] = answer(200, { demo: false, sign_up: false, reset: false });
    open(<SignIn />);
    expect(await screen.findByText("Accounts are made by the person who runs this installation.")).toBeInTheDocument();
    for (const name of ["Forgot your password?", "Create one"]) {
      expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
    }
    expect(screen.queryByRole("button", { name: "Try the demo" })).not.toBeInTheDocument();
  });

  it("offers signing up, a forgotten password and the demo when the installation does", async () => {
    answers["GET /api/auth/options"] = answer(200, { demo: true, sign_up: true, reset: true });
    open(<SignIn />);
    expect(await screen.findByRole("link", { name: "Create one" })).toHaveAttribute("href", "/sign-up");
    expect(screen.getByRole("link", { name: "Forgot your password?" })).toHaveAttribute("href", "/forgot-password");
    expect(screen.getByRole("button", { name: "Try the demo" })).toBeInTheDocument();
  });

  it("signs in as the demo with one press, sending no password", async () => {
    answers["GET /api/auth/options"] = answer(200, { demo: true, sign_up: false, reset: false });
    answers["POST /api/auth/demo"] = answer(200, { user: { id: "u-9", email: "demo@example.com", name: "Demo" } });
    open(<SignIn />);
    answers["GET /api/me"] = answer(200, { user: ADA, workspaces: [ANALYTICS] });
    await userEvent.click(await screen.findByRole("button", { name: "Try the demo" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
    expect(calls.find((c) => c.path === "/api/auth/demo")).toMatchObject({ method: "POST", body: undefined });
  });

  it("shows why the demo cannot be used", async () => {
    answers["GET /api/auth/options"] = answer(200, { demo: true, sign_up: false, reset: false });
    answers["POST /api/auth/demo"] = failure(503, "demo_unavailable", "The demo is not available at the moment.");
    open(<SignIn />);
    await userEvent.click(await screen.findByRole("button", { name: "Try the demo" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The demo is not available at the moment.");
    expect(router.replace).not.toHaveBeenCalled();
  });
});
