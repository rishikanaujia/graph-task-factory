// The Run defaults page, with the API replaced by fixed answers.

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RunDefaultsPage from "@/app/w/[workspaceId]/settings/run-defaults/page";
import { SessionProvider } from "@/components/session";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useParams: () => ({ workspaceId: "w-1" }),
  useSelectedLayoutSegment: () => "settings",
}));

const URL = "/api/workspaces/w-1/settings/run-defaults";
const OWN = { count: 6, shapes: ["filter", "join", "aggregate", "ranking"], max_joins: 3, repairs: 2, max_tasks: 50, set_by_workspace: false };

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer>;
let sent: { method: string; path: string; body?: Record<string, unknown> }[];

function answer(status: number, body?: unknown): Answer {
  return { status, body };
}

function as(role: string) {
  answers["GET /api/me"] = answer(200, {
    user: { id: "u-1", email: "ada@example.com", name: "Ada" },
    workspaces: [{ id: "w-1", name: "Analytics", role }],
  });
}

beforeEach(() => {
  sent = [];
  answers = { [`GET ${URL}`]: answer(200, OWN) };
  as("owner");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    if (method !== "GET") sent.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(JSON.stringify(found.body), { status: found.status });
  });
});

function open() {
  return render(
    <SessionProvider>
      <RunDefaultsPage />
    </SessionProvider>,
  );
}

describe("what a run starts with", () => {
  it("shows the installation's where the workspace has set none, and says no setting reaches the checks", async () => {
    open();
    expect(await screen.findByLabelText("Tasks to propose")).toHaveValue("6");
    expect(screen.getByText("This workspace has set none: these are the installation's.")).toBeInTheDocument();
    expect(screen.getByText(/Nothing here changes the checks a task must pass/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Run defaults" })).toHaveAttribute("aria-current", "page");
  });

  it("lets an owner set them, and shows them as the server kept them", async () => {
    answers[`PUT ${URL}`] = answer(200, { ...OWN, count: 12, shapes: ["filter", "ranking"], max_joins: 1, set_by_workspace: true });
    open();
    const tasks = await screen.findByLabelText("Tasks to propose");
    await userEvent.clear(tasks);
    await userEvent.type(tasks, "12");
    await userEvent.click(screen.getByLabelText(/^Join/));
    await userEvent.click(screen.getByLabelText(/^Aggregate/));
    await userEvent.selectOptions(screen.getByLabelText("Most joins in a task"), "1");
    await userEvent.click(screen.getByRole("button", { name: "Save defaults" }));
    expect(await screen.findByRole("status")).toHaveTextContent("The start form begins with these from now on.");
    expect(sent).toEqual([
      { method: "PUT", path: URL, body: { count: 12, shapes: ["filter", "ranking"], max_joins: 1, repairs: 2 } },
    ]);
    expect(screen.getByText("These were set for this workspace.")).toBeInTheDocument();
  });

  it("refuses too many tasks or no shape without asking the server, and shows a refusal from it", async () => {
    open();
    const tasks = await screen.findByLabelText("Tasks to propose");
    await userEvent.clear(tasks);
    await userEvent.type(tasks, "51");
    await userEvent.click(screen.getByRole("button", { name: "Save defaults" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Choose between 1 and 50 tasks.");
    expect(sent).toEqual([]);
    await userEvent.clear(tasks);
    await userEvent.type(tasks, "5");
    answers[`PUT ${URL}`] = answer(422, { error: { code: "invalid_run_defaults", message: "A run can be asked for at most 4 tasks." } });
    await userEvent.click(screen.getByRole("button", { name: "Save defaults" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("at most 4 tasks");
  });

  it("gives anyone but an owner the defaults to read and nothing to change", async () => {
    as("editor");
    open();
    expect(await screen.findByLabelText("Tasks to propose")).toBeDisabled();
    expect(screen.getByLabelText(/^Filter/)).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save defaults" })).not.toBeInTheDocument();
    expect(screen.getByText("Only an owner of this workspace changes these.")).toBeInTheDocument();
  });
});
