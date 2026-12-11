// The task-set screens, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import TaskPage from "@/app/w/[workspaceId]/tasks/[taskId]/page";
import Tasks from "@/app/w/[workspaceId]/tasks/page";
import TaskSetPage from "@/app/w/[workspaceId]/tasks/sets/[setId]/page";
import VersionPage from "@/app/w/[workspaceId]/tasks/sets/[setId]/versions/[number]/page";
import TaskSets from "@/app/w/[workspaceId]/tasks/sets/page";
import { SessionProvider } from "@/components/session";

const router = { replace: vi.fn(), push: vi.fn() };
let params: Record<string, string> = {};

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => params,
  useSelectedLayoutSegment: () => "tasks",
}));

const SETS = "/api/workspaces/w-1/task-sets";
const ONE = `${SETS}/s-1`;
const TASK = {
  id: "k-1",
  connection_id: "c-1",
  connection_name: "Warehouse",
  run_id: "r-1",
  title: "Orders by store",
  shape: "join",
  difficulty: "medium",
  tables: ["orders"],
  revision: 1,
  standing: "approved",
  created_at: "2026-12-08T10:00:00Z",
  reviewed_at: "2026-12-08T11:00:00Z",
  reviewed_by: "Ada",
  data: "not_checked",
  data_checked_at: null,
};
const OTHER = { ...TASK, id: "k-2", title: "<i>Regions</i>", shape: "filter" };
const SUMMARY = {
  id: "s-1",
  connection_id: "c-1",
  connection_name: "Warehouse",
  name: "Baseline",
  note: "What we measure on.",
  tasks: 2,
  created_at: "2026-12-08T10:00:00Z",
  changed_at: "2026-12-08T12:00:00Z",
  latest_version: null,
};
const DATA_COUNTS = { answers: 0, stale: 0, not_checked: 2 };
const NO_CHECKS = { checks: [], can_start: true, code: "", reason: "", tasks: 1 };
const SET = { ...SUMMARY, items: [TASK, OTHER], blockers: [], notes: [], max_tasks: 500, versions: [] };
const CHECK = {
  graph_built_at: "2026-12-08T09:00:00Z",
  tasks: [
    { task_id: "k-1", readable: true, problem: "", data_state: "unchanged", detail: "" },
    { task_id: "k-2", readable: true, problem: "", data_state: "unchanged", detail: "" },
  ],
};
const FROZEN = { number: 1, note: "The first cut.", tasks: 2, fingerprint: "a".repeat(64), frozen_at: "2026-12-08T13:00:00Z", frozen_by: "Ada" };
const ITEM = { place: 1, task_id: "k-1", title: "Orders by store", shape: "join", difficulty: "medium", revision: 1, result_fingerprint: "r1", content_fingerprint: "c1", data_state: "unchanged", standing_now: "approved", current_revision: 1 };
const VERSION = {
  ...FROZEN,
  set_id: "s-1",
  set_name: "Baseline",
  set_name_now: "Baseline",
  connection_id: "c-1",
  connection_name: "Warehouse",
  items: [ITEM, { ...ITEM, place: 2, task_id: "k-2", title: "<i>Regions</i>", shape: "filter", data_state: "changed" }],
};

type Answer = { status: number; body?: unknown; headers?: Record<string, string> };
let answers: Record<string, Answer>;
let sent: { method: string; path: string; body?: Record<string, unknown> }[];
let saved: string[];

function answer(status: number, body?: unknown, headers?: Record<string, string>): Answer {
  return { status, body, headers };
}

function refusal(status: number, code: string, message: string): Answer {
  return answer(status, { error: { code, message } });
}

function as(role: string) {
  answers["GET /api/me"] = answer(200, {
    user: { id: "u-1", email: "ada@example.com", name: "Ada" },
    workspaces: [{ id: "w-1", name: "Analytics", role }],
  });
}

beforeEach(() => {
  sent = [];
  saved = [];
  router.push.mockClear();
  params = { workspaceId: "w-1", setId: "s-1", number: "1", taskId: "k-1" };
  answers = {
    [`GET ${SETS}`]: answer(200, { sets: [SUMMARY] }),
    [`GET ${ONE}`]: answer(200, SET),
    [`GET ${ONE}/check`]: answer(200, CHECK),
    "GET /api/workspaces/w-1/connections/c-1/data-checks": answer(200, NO_CHECKS),
    [`GET ${ONE}/versions/1`]: answer(200, VERSION),
    "GET /api/workspaces/w-1/evaluations?task_set=s-1&version=1": answer(200, { evaluations: [] }),
    "GET /api/workspaces/w-1/connections": answer(200, { connections: [{ id: "c-1", name: "Warehouse" }, { id: "c-2", name: "Ledger" }] }),
  };
  as("editor");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    if (method !== "GET") sent.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    const body = found.status === 204 ? null : typeof found.body === "string" ? found.body : JSON.stringify(found.body);
    return new Response(body, { status: found.status, headers: found.headers });
  });
  vi.stubGlobal("URL", { ...URL, createObjectURL: () => "blob:made", revokeObjectURL: () => undefined });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    saved.push(this.download);
  });
});

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

describe("the task sets of a workspace", () => {
  it("lists each set with its connection, its size and its latest version", async () => {
    answers[`GET ${SETS}`] = answer(200, { sets: [SUMMARY, { ...SUMMARY, id: "s-2", name: "Frozen once", latest_version: 3 }] });
    open(<TaskSets />);
    const row = (await screen.findByRole("link", { name: "Baseline" })).closest("tr")!;
    expect(row).toHaveTextContent("Warehouse");
    expect(row).toHaveTextContent("2 tasks");
    expect(row).toHaveTextContent("Never frozen");
    expect(screen.getByRole("link", { name: "Version 3" })).toHaveAttribute("href", "/w/w-1/tasks/sets/s-2/versions/3");
    expect(screen.getByRole("link", { name: "Task sets" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "All tasks" })).toHaveAttribute("href", "/w/w-1/tasks");
  });

  it("lets an editor make a set for a connection and goes to it, and shows a refusal", async () => {
    answers[`POST ${SETS}`] = refusal(422, "invalid_task_set", "This connection already has a task set called 'Baseline'.");
    open(<TaskSets />);
    await userEvent.selectOptions(await screen.findByLabelText("Connection"), "c-2");
    await userEvent.type(screen.getByLabelText("Name"), "Baseline");
    await userEvent.click(screen.getByRole("button", { name: "Make set" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already has a task set called 'Baseline'");
    answers[`POST ${SETS}`] = answer(201, { ...SET, id: "s-9", items: [], tasks: 0 });
    await userEvent.click(screen.getByRole("button", { name: "Make set" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/tasks/sets/s-9"));
    expect(sent.at(-1)).toEqual({ method: "POST", path: SETS, body: { connection_id: "c-2", name: "Baseline", note: "" } });
  });

  it("offers a viewer no way to make a set", async () => {
    as("viewer");
    open(<TaskSets />);
    expect(await screen.findByRole("link", { name: "Baseline" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "New set" })).not.toBeInTheDocument();
  });
});

describe("a task set", () => {
  it("shows its tasks in order with how each stands and whether its data has changed, as text", async () => {
    const { container } = open(<TaskSetPage />);
    const first = (await screen.findByRole("link", { name: "Orders by store" })).closest("tr")!;
    expect(first).toHaveTextContent("1.");
    expect(first).toHaveTextContent("Approved");
    // How its data stands by a check, and beside it what the graph knows of its tables.
    expect(first).toHaveTextContent("Not checked");
    expect(first).toHaveTextContent("Its tables, by the graph: as it was");
    expect(screen.getByRole("link", { name: "<i>Regions</i>" })).toBeInTheDocument();
    expect(container.querySelector("th i")).toBeNull();
    expect(screen.getByText(/compared with the graph as built/)).toBeInTheDocument();
    expect(screen.getByText("This set has never been frozen.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Freeze as version 1" })).toBeEnabled();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it("says what stops it being frozen, above a button that cannot be pressed", async () => {
    const rejected = { ...OTHER, standing: "rejected" };
    answers[`GET ${ONE}`] = answer(200, {
      ...SET,
      items: [TASK, rejected],
      blockers: [{ code: "rejected_in_review", message: "1 task was rejected in review. Take it out.", task_ids: ["k-2"] }],
    });
    answers[`GET ${ONE}/check`] = answer(200, {
      ...CHECK,
      tasks: [{ task_id: "k-1", readable: false, problem: "Its package cannot be read: a file is missing.", data_state: "not_known", detail: "" }, CHECK.tasks[1]],
    });
    open(<TaskSetPage />);
    const note = await screen.findByRole("note");
    expect(note).toHaveTextContent("It cannot be frozen as it stands.");
    expect(note).toHaveTextContent("1 task was rejected in review. Take it out.");
    expect(note).toHaveTextContent("1 task's package cannot be read. Take it out.");
    expect(screen.getByRole("button", { name: "Freeze as version 1" })).toBeDisabled();
    expect(screen.getByText("Package cannot be read")).toBeInTheDocument();
    expect(screen.getByText("Rejected in review")).toBeInTheDocument();
  });

  it("says before freezing that data has changed, and does not refuse for it", async () => {
    answers[`GET ${ONE}/check`] = answer(200, {
      ...CHECK,
      tasks: [CHECK.tasks[0], { task_id: "k-2", readable: true, problem: "", data_state: "changed", detail: "orders: Its data has changed." }],
    });
    open(<TaskSetPage />);
    const note = await screen.findByRole("note");
    expect(note).toHaveTextContent("Before you freeze.");
    expect(note).toHaveTextContent("The data of 1 task may have changed");
    expect(note).toHaveTextContent("the version records it");
    expect(screen.getByText("orders: Its data has changed.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Freeze as version 1" })).toBeEnabled();
  });

  it("freezes with a note and goes to the version, and shows a refusal from the server", async () => {
    answers[`POST ${ONE}/freeze`] = refusal(409, "cannot_freeze", "1 task was rejected in review. Take it out.");
    open(<TaskSetPage />);
    await userEvent.type(await screen.findByLabelText("A note on this version (optional)"), "The first cut.");
    await userEvent.click(screen.getByRole("button", { name: "Freeze as version 1" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("1 task was rejected in review");
    answers[`POST ${ONE}/freeze`] = answer(201, VERSION);
    await userEvent.click(screen.getByRole("button", { name: "Freeze as version 1" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/tasks/sets/s-1/versions/1"));
    expect(sent.at(-1)).toEqual({ method: "POST", path: `${ONE}/freeze`, body: { note: "The first cut." } });
  });

  it("takes a task out, renames the set, and lists its versions", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...SET, latest_version: 1, versions: [FROZEN] });
    answers[`DELETE ${ONE}/tasks/k-2`] = answer(200, SET);
    answers[`PATCH ${ONE}`] = answer(200, SET);
    open(<TaskSetPage />);
    const version = (await screen.findByRole("link", { name: "Version 1" })).closest("tr")!;
    expect(version).toHaveTextContent("The first cut.");
    expect(version).toHaveTextContent("by Ada");
    expect(version).toHaveTextContent("aaaaaaaaaaaa…");
    expect(screen.getByRole("button", { name: "Freeze as version 2" })).toBeInTheDocument();
    // A set that has been frozen is kept: no way to delete it is offered.
    expect(screen.queryByRole("button", { name: "Delete set" })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Take out <i>Regions</i>" }));
    await waitFor(() => expect(sent).toEqual([{ method: "DELETE", path: `${ONE}/tasks/k-2`, body: undefined }]));
    await userEvent.click(screen.getByRole("button", { name: "Rename" }));
    const name = screen.getByLabelText("Name");
    expect(name).toHaveValue("Baseline");
    await userEvent.clear(name);
    await userEvent.type(name, "June baseline");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent.at(-1)).toEqual({ method: "PATCH", path: ONE, body: { name: "June baseline", note: "What we measure on." } }));
  });

  it("still shows the set when its packages cannot be looked at, and says the check was not made", async () => {
    answers[`GET ${ONE}/check`] = refusal(503, "tasks_unavailable", "Tasks cannot be read just now. Try again in a moment.");
    open(<TaskSetPage />);
    expect(await screen.findByRole("link", { name: "Orders by store" })).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent("could not be looked at just now: Tasks cannot be read just now.");
    expect(screen.getAllByText("Not checked")).toHaveLength(2);
  });

  it("lets an editor delete a set that was never frozen, and gives a viewer nothing to change", async () => {
    answers[`DELETE ${ONE}`] = answer(204);
    const first = open(<TaskSetPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete set" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/tasks/sets"));
    first.unmount();

    as("viewer");
    open(<TaskSetPage />);
    expect(await screen.findByText("An editor or an owner of this workspace can freeze it.")).toBeInTheDocument();
    for (const name of [/Freeze as version/, "Rename", "Delete set", /Take out/]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });
});

describe("a frozen version", () => {
  it("shows what it is and its tasks as frozen, with nothing that changes it", async () => {
    const { container } = open(<VersionPage />);
    expect(await screen.findByRole("heading", { name: "Baseline, version 1" })).toBeInTheDocument();
    expect(screen.getByText(/A version never changes/)).toBeInTheDocument();
    expect(screen.getByText("a".repeat(64))).toBeInTheDocument();
    expect(screen.getByText("The first cut.")).toBeInTheDocument();
    const rows = within(screen.getByRole("table", { name: "The tasks, as frozen" })).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("1. Orders by store");
    expect(rows[2]).toHaveTextContent("Changed");
    expect(container.querySelector("th i")).toBeNull();
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Download", "Export"]);
    expect(screen.getByRole("link", { name: "Evaluate this version" })).toHaveAttribute(
      "href",
      "/w/w-1/tasks/sets/s-1/versions/1/evaluate",
    );
    expect(screen.getByText("This version has not been evaluated.")).toBeInTheDocument();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    expect(screen.getByText(/It was not checked again when it was frozen/)).toBeInTheDocument();
  });

  it("says what has happened to its tasks since, and that the version is as it was", async () => {
    answers[`GET ${ONE}/versions/1`] = answer(200, {
      ...VERSION,
      set_name_now: "Renamed since",
      items: [{ ...ITEM, standing_now: "rejected" }, { ...ITEM, place: 2, task_id: "k-2", title: "Regions", current_revision: 2 }],
    });
    open(<VersionPage />);
    const note = await screen.findByRole("note");
    expect(note).toHaveTextContent("2 tasks of it have been rejected in review or edited");
    expect(note).toHaveTextContent("The version is as it was");
    expect(screen.getByText("Rejected in review")).toBeInTheDocument();
    expect(screen.getByText("Edited since: now at revision 2")).toBeInTheDocument();
    expect(screen.getByText(/The set is now called Renamed since/)).toBeInTheDocument();
  });

  it("downloads the version, and says so when it cannot be given whole", async () => {
    answers[`GET ${ONE}/versions/1/download`] = answer(200, "PK", { "content-disposition": 'attachment; filename="baseline-v1.zip"' });
    open(<VersionPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Download" }));
    await waitFor(() => expect(saved).toEqual(["baseline-v1.zip"]));
    answers[`GET ${ONE}/versions/1/download`] = refusal(409, "version_incomplete", "This version cannot be given whole: A task's package is not as this version recorded it.");
    await userEvent.click(screen.getByRole("button", { name: "Download" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("is not as this version recorded it");
    expect(saved).toEqual(["baseline-v1.zip"]);
  });
});

describe("exporting a version as records", () => {
  const EXPORT = `${ONE}/versions/1/export`;

  it("says what the file will hold before anything is exported, and asks for exactly what was chosen", async () => {
    answers[`GET ${EXPORT}?format=records&sql=true&results=true`] = answer(200, "PK", { "content-disposition": 'attachment; filename="baseline-v1-records.zip"' });
    answers[`GET ${EXPORT}?format=bird&sql=false&results=false&db_id=retail_a`] = answer(200, "PK", { "content-disposition": 'attachment; filename="baseline-v1-bird-no-sql-no-results.zip"' });
    open(<VersionPage />);
    const form = await screen.findByRole("region", { name: "Export as records" });
    expect(form).toHaveTextContent("not those benchmarks");
    expect(form).toHaveTextContent("a benchmark's own scoring scripts cannot score the file as it is");
    expect(form).toHaveTextContent(
      "What the file will hold. The questions, reference SQL and expected results of 2 tasks, and a description of the tables they read. Nothing is left out. The expected results are rows from the database.",
    );
    expect(within(form).getByRole("radio", { name: /^Records/ })).toBeChecked();
    expect(saved).toEqual([]);
    await userEvent.click(within(form).getByRole("button", { name: "Export" }));
    await waitFor(() => expect(saved).toEqual(["baseline-v1-records.zip"]));

    await userEvent.click(within(form).getByRole("radio", { name: /^BIRD's field names/ }));
    await userEvent.click(within(form).getByRole("checkbox", { name: "Leave out the reference SQL" }));
    await userEvent.click(within(form).getByRole("checkbox", { name: "Leave out the expected results" }));
    await userEvent.type(within(form).getByLabelText("Name for the database in the file"), "retail_a");
    expect(form).toHaveTextContent(
      "What the file will hold. The questions of 2 tasks, and a description of the tables they read. No reference SQL and no expected results. A question may still name a value stored in the database.",
    );
    await userEvent.click(within(form).getByRole("button", { name: "Export" }));
    await waitFor(() => expect(saved).toEqual(["baseline-v1-records.zip", "baseline-v1-bird-no-sql-no-results.zip"]));
  });

  it("refuses a name that is not one before asking, and shows what the server refused", async () => {
    open(<VersionPage />);
    const form = await screen.findByRole("region", { name: "Export as records" });
    // What was typed stays as typed: a space is refused, not dropped without a word.
    await userEvent.type(within(form).getByLabelText("Name for the database in the file"), "retail a");
    expect(within(form).getByLabelText("Name for the database in the file")).toHaveValue("retail a");
    expect(within(form).getByRole("alert")).toHaveTextContent("letters, digits, hyphens and underscores");
    expect(within(form).getByRole("button", { name: "Export" })).toBeDisabled();
    await userEvent.clear(within(form).getByLabelText("Name for the database in the file"));
    answers[`GET ${EXPORT}?format=records&sql=true&results=true`] = refusal(409, "version_incomplete", "This version cannot be given whole: A task's package is not as this version recorded it.");
    await userEvent.click(within(form).getByRole("button", { name: "Export" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent("is not as this version recorded it");
    expect(saved).toEqual([]);
  });
});

describe("gathering tasks into a set", () => {
  const LIST = "/api/workspaces/w-1/tasks";
  const COUNTS = { waiting: 0, approved: 2, rejected: 0 };

  it("lets an editor tick approved tasks of one connection and add them together", async () => {
    answers[`GET ${LIST}?standing=waiting&limit=50&offset=0`] = answer(200, { tasks: [], total: 0, counts: COUNTS, data_counts: DATA_COUNTS });
    answers[`GET ${LIST}?standing=approved&limit=50&offset=0`] = answer(200, { tasks: [TASK, OTHER], total: 2, counts: COUNTS, data_counts: DATA_COUNTS });
    answers[`GET ${LIST}?standing=approved&connection=c-1&limit=50&offset=0`] = answer(200, { tasks: [TASK, OTHER], total: 2, counts: COUNTS, data_counts: DATA_COUNTS });
    answers[`PUT ${ONE}/tasks`] = answer(200, SET);
    open(<Tasks />);
    await userEvent.click(await screen.findByRole("button", { name: "Approved (2)" }));
    await screen.findByRole("link", { name: "Orders by store" });
    // Nothing can be ticked until one connection is chosen: a set is of one connection.
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Connection"), "c-1");
    await userEvent.click(await screen.findByLabelText("Choose Orders by store"));
    await userEvent.click(screen.getByLabelText("Choose <i>Regions</i>"));
    expect(screen.getByText(/2 ticked\./)).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Add 2 tasks" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Added to Baseline.");
    expect(sent).toEqual([{ method: "PUT", path: `${ONE}/tasks`, body: { task_ids: ["k-1", "k-2"] } }]);
    expect(screen.getByText(/None is ticked\./)).toBeInTheDocument();
  });

  it("needs no connection chosen when the workspace has only one", async () => {
    answers["GET /api/workspaces/w-1/connections"] = answer(200, { connections: [{ id: "c-1", name: "Warehouse" }] });
    answers[`GET ${LIST}?standing=waiting&limit=50&offset=0`] = answer(200, { tasks: [], total: 0, counts: COUNTS, data_counts: DATA_COUNTS });
    answers[`GET ${LIST}?standing=approved&limit=50&offset=0`] = answer(200, { tasks: [TASK], total: 1, counts: COUNTS, data_counts: DATA_COUNTS });
    answers[`PUT ${ONE}/tasks`] = answer(200, SET);
    open(<Tasks />);
    await userEvent.click(await screen.findByRole("button", { name: "Approved (2)" }));
    // No choice of connection is offered, and the tasks can be ticked and downloaded all the same.
    expect(screen.queryByLabelText("Connection")).not.toBeInTheDocument();
    await userEvent.click(await screen.findByLabelText("Choose Orders by store"));
    await userEvent.click(await screen.findByRole("button", { name: "Add to set" }));
    await waitFor(() => expect(sent).toEqual([{ method: "PUT", path: `${ONE}/tasks`, body: { task_ids: ["k-1"] } }]));
    expect(screen.getByRole("button", { name: "Download approved tasks" })).toBeInTheDocument();
  });

  it("adds a task to a set from its own page, names the sets it is in, and shows a refusal", async () => {
    const full = { ...TASK, result_fingerprint: null, snapshot: "s-1", package: null, package_problem: "Not read here.", graph: null, graph_problem: "", reviews: [], rejection_reasons: [], sets: [{ id: "s-7", name: "Older" }], revisions: 1, edited: false, origin: "generated", left_outline: false, refused_before: 0, refused_by_solvers: 0, data_check: null, data_checks: [] };
    answers[`GET ${LIST}/k-1`] = answer(200, full);
    answers[`GET ${SETS}`] = answer(200, { sets: [SUMMARY, { ...SUMMARY, id: "s-7", name: "Older" }, { ...SUMMARY, id: "s-8", name: "Of another connection", connection_id: "c-2" }] });
    answers[`PUT ${ONE}/tasks`] = refusal(422, "invalid_task_set", "A task set holds at most 500 tasks.");
    open(<TaskPage />);
    expect(await screen.findByRole("link", { name: "Older" })).toHaveAttribute("href", "/w/w-1/tasks/sets/s-7");
    const choice = await screen.findByLabelText("Task set");
    // Only sets of the task's connection that do not hold it already.
    expect(within(choice).getAllByRole("option").map((o) => o.textContent)).toEqual(["Baseline"]);
    await userEvent.click(screen.getByRole("button", { name: "Add to set" }));
    expect(await screen.findByText("A task set holds at most 500 tasks.")).toBeInTheDocument();
    answers[`PUT ${ONE}/tasks`] = answer(200, SET);
    await userEvent.click(screen.getByRole("button", { name: "Add to set" }));
    expect(await screen.findByText(/Added to Baseline\./)).toBeInTheDocument();
    expect(sent.at(-1)).toEqual({ method: "PUT", path: `${ONE}/tasks`, body: { task_ids: ["k-1"] } });
  });

  it("offers no way to gather a task that is not approved, and none to a viewer", async () => {
    const full = { ...TASK, standing: "waiting", result_fingerprint: null, snapshot: "s-1", package: null, package_problem: "Not read here.", graph: null, graph_problem: "", reviews: [], rejection_reasons: [], sets: [], revisions: 1, edited: false, origin: "generated", left_outline: false, refused_before: 0, refused_by_solvers: 0, data_check: null, data_checks: [] };
    answers[`GET ${LIST}/k-1`] = answer(200, full);
    const first = open(<TaskPage />);
    expect(await screen.findByText("Only an approved task is gathered into a set.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Task set")).not.toBeInTheDocument();
    first.unmount();

    as("viewer");
    answers[`GET ${LIST}/k-1`] = answer(200, { ...full, standing: "approved" });
    open(<TaskPage />);
    expect(await screen.findByText("In no task set.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Task set")).not.toBeInTheDocument();
  });
});
