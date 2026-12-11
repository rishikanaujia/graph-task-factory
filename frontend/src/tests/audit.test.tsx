// The audit log's page, with the API replaced by fixed answers.

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AuditLog from "@/app/w/[workspaceId]/settings/audit/page";
import Members from "@/app/w/[workspaceId]/settings/members/page";
import { SessionProvider } from "@/components/session";
import { actionLabel, detailPairs, KIND_VALUES, kindLabel, KNOWN_ACTIONS, moment } from "@/lib/audit";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useParams: () => ({ workspaceId: "w-1" }),
  useSelectedLayoutSegment: () => "settings",
}));

const URL = "/api/workspaces/w-1/audit";
const KINDS = ["members", "connections", "graph", "runs", "tasks", "settings"];
const ACTORS = ["ada@example.com", "ben@example.com"];
const ROLE = {
  id: "a-1",
  at: "2026-12-08T10:00:00Z",
  actor: "ada@example.com",
  action: "member.role_changed",
  kind: "members",
  target: "ben@example.com",
  details: { from: "viewer", to: "editor" },
};
const REVIEW = {
  id: "a-2",
  at: "2026-12-07T09:30:00Z",
  actor: "ben@example.com",
  action: "task.reviewed",
  kind: "tasks",
  target: "<b>Warehouse</b>",
  details: { decision: "rejected", reason: "trivial", note_characters: 0, account_made: false },
};

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer>;
let asked: string[];

function answer(status: number, body?: unknown): Answer {
  return { status, body };
}

function page(entries: unknown[], total = entries.length) {
  return answer(200, { entries, total, actors: ACTORS, kinds: KINDS });
}

function as(role: string) {
  answers["GET /api/me"] = answer(200, {
    user: { id: "u-1", email: "ada@example.com", name: "Ada" },
    workspaces: [{ id: "w-1", name: "Analytics", role }],
  });
}

beforeEach(() => {
  asked = [];
  answers = { [`GET ${URL}?limit=50&offset=0`]: page([ROLE, REVIEW]) };
  as("owner");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    asked.push(`${method} ${path}`);
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(JSON.stringify(found.body), { status: found.status });
  });
});

function open(what: React.ReactNode = <AuditLog />) {
  return render(<SessionProvider>{what}</SessionProvider>);
}

describe("what the audit log says", () => {
  it("names an action in words, and one it does not know as it was recorded", () => {
    expect(actionLabel("member.role_changed")).toBe("Changed a role");
    expect(actionLabel("something.new")).toBe("something.new");
    // Those written since the page was first made are in words too, never shown by their names.
    expect(actionLabel("task.edit_submitted")).toBe("Submitted an edit of a task");
    expect(actionLabel("task_set.frozen")).toBe("Froze a version of a set");
    expect(actionLabel("evaluation.started")).toBe("Started an evaluation");
    expect(KNOWN_ACTIONS.filter((action) => actionLabel(action) === action)).toEqual([]);
    expect(KIND_VALUES).toContain("evaluations");
    expect(kindLabel("evaluations")).toBe("Evaluations");
  });

  it("shows what was recorded as pairs, and a moment in UTC", () => {
    const recorded = { note_characters: 0, account_made: false, asked: { count: 3, max_joins: 2, shapes: ["filter", "join"] }, by: null, changed: ["a", "b"], none: [] };
    expect(detailPairs(recorded)).toEqual([
      { name: "note characters", value: "0" },
      { name: "account made", value: "no" },
      { name: "asked", value: "count 3 · max joins 2 · shapes filter, join" },
      { name: "by", value: "none" },
      { name: "changed", value: "a, b" },
      { name: "none", value: "none" },
    ]);
    expect(actionLabel("member.added")).toBe("Added a member");
    expect(moment("2026-12-08T10:00:00Z")).toBe("8 Dec 2026, 10:00 UTC");
  });
});

describe("the audit log", () => {
  it("shows each entry: when, who, what, on what, and what was recorded, all as text", async () => {
    const { container } = open();
    const row = (await screen.findByText("Changed a role")).closest("tr")!;
    expect(row).toHaveTextContent("8 Dec 2026, 10:00 UTC");
    expect(row).toHaveTextContent("ada@example.com");
    expect(row).toHaveTextContent("ben@example.com");
    expect(row).toHaveTextContent("from: viewer");
    expect(row).toHaveTextContent("to: editor");
    const review = screen.getByText("Reviewed a task").closest("tr")!;
    expect(review).toHaveTextContent("<b>Warehouse</b>");
    expect(review).toHaveTextContent("note characters: 0");
    expect(container.querySelector("td b")).toBeNull();
    expect(screen.getByText("1 to 2 of 2")).toBeInTheDocument();
    expect(screen.getByText(/It cannot be edited, here or anywhere/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Delete|Edit|Remove/ })).not.toBeInTheDocument();
  });

  it("narrows by kind, by person and by days, starting again from the newest each time", async () => {
    answers[`GET ${URL}?kind=tasks&limit=50&offset=0`] = page([REVIEW]);
    answers[`GET ${URL}?kind=tasks&actor=ben%40example.com&limit=50&offset=0`] = page([REVIEW]);
    answers[`GET ${URL}?kind=tasks&actor=ben%40example.com&since=2026-12-07&limit=50&offset=0`] = page([]);
    open();
    await userEvent.selectOptions(await screen.findByLabelText("Kind"), "tasks");
    await waitFor(() => expect(screen.queryByText("Changed a role")).not.toBeInTheDocument());
    await userEvent.selectOptions(await screen.findByLabelText("Who"), await screen.findByRole("option", { name: "ben@example.com" }));
    await userEvent.type(screen.getByLabelText("From"), "2026-12-07");
    expect(await screen.findByText("Nothing was recorded that matches.")).toBeInTheDocument();
    expect(asked.at(-1)).toBe(`GET ${URL}?kind=tasks&actor=ben%40example.com&since=2026-12-07&limit=50&offset=0`);
  });

  it("goes to earlier entries a page at a time, and back", async () => {
    answers[`GET ${URL}?limit=50&offset=0`] = page([ROLE], 51);
    answers[`GET ${URL}?limit=50&offset=50`] = page([REVIEW], 51);
    open();
    expect(await screen.findByText("1 to 1 of 51")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Later" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Earlier" }));
    expect(await screen.findByText("Reviewed a task")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Earlier" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Later" }));
    expect(await screen.findByText("Changed a role")).toBeInTheDocument();
  });

  it("tells anyone but an owner that it is not theirs to read, asks the server nothing, and offers them no link", async () => {
    as("editor");
    const first = open();
    expect(await screen.findByText("Only an owner of this workspace reads its audit log.")).toBeInTheDocument();
    expect(asked.filter((request) => request.includes("/audit"))).toEqual([]);
    expect(screen.queryByRole("link", { name: "Audit log" })).not.toBeInTheDocument();
    first.unmount();

    answers["GET /api/workspaces/w-1/members"] = answer(200, { members: [], invitations: [] });
    const asEditor = open(<Members />);
    expect(await screen.findByRole("link", { name: "Members" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Audit log" })).not.toBeInTheDocument();
    asEditor.unmount();

    as("owner");
    open(<Members />);
    expect(await screen.findByRole("link", { name: "Audit log" })).toHaveAttribute("href", "/w/w-1/settings/audit");
  });
});
