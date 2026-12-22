// The run screens, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RunPage from "@/app/w/[workspaceId]/connections/[connectionId]/runs/[runId]/page";
import StartRun from "@/app/w/[workspaceId]/connections/[connectionId]/runs/new/page";
import Runs from "@/app/w/[workspaceId]/runs/page";
import { RunsPanel } from "@/components/connections/RunsPanel";
import { SessionProvider } from "@/components/session";
import { checkLabel, countsLine, runUnderWay, taskLabel, whereItIs } from "@/lib/runs";

const router = { replace: vi.fn(), push: vi.fn() };
let params: Record<string, string> = {};

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => params,
  useSelectedLayoutSegment: () => "runs",
}));

const ONE = "/api/workspaces/w-1/connections/c-1";
const RUNS = `${ONE}/runs`;
const LOCAL = { provider: "ollama", model: "qwen3:8b", local: true };
const ROLES = ["designer", "author", "solver", "describer"].map((role) => ({ role, ...LOCAL }));
const READY = {
  can_start: true,
  code: "",
  reason: "",
  max_tasks: 50,
  roles: ROLES,
  graph: { snapshot: "s-9044ad1", tables: 10, columns: 50, values: 710, personal_columns: 1 },
  names_kept: false,
  defaults: { count: 6, shapes: ["filter", "join", "aggregate", "ranking"], max_joins: 3, repairs: 2 },
  local_only: false,
};
const OFFERS = [
  { provider: "litellm", local: false, models: ["big"], problem: "", reported_at: "2026-12-08T10:00:00Z" },
  { provider: "ollama", local: true, models: ["qwen3:8b", "smaller"], problem: "", reported_at: "2026-12-08T10:00:00Z" },
];
const NONE = { pending: 0, accepted: 0, ambiguous: 0, unsolved: 0, rejected_by_the_checks: 0, not_written: 0 };
const RUN = {
  id: "r-1",
  connection_id: "c-1",
  connection_name: "Warehouse",
  status: "running",
  stage: "working",
  asked: { count: 3, shapes: ["filter", "join"], max_joins: 2, repairs: 2, names_kept: false },
  seed: 11,
  models: [{ role: "author", provider: "ollama", model: "qwen3:8b", local: null }],
  found: {
    outlines_drawn: 6,
    duplicates: 1,
    proposed: 3,
    refused: [{ outline: "Rows of orders by channel", reason: "Nobody counts these." }],
    not_answered: [],
    tried: true,
    dropped_when_tried: [{ outline: "Rows of orders in Mars", reason: "Tried against the database: The query returns no rows." }],
  },
  counts: { ...NONE, pending: 1, accepted: 1, rejected_by_the_checks: 1 },
  requested_at: "2026-12-08T10:00:00Z",
  started_at: "2026-12-08T10:00:01Z",
  finished_at: null,
  cancel_requested: false,
  stopped: "",
};
const PASSED = { name: "sql_parses", passed: true, detail: "It parses." };
const TASK = {
  shape: "filter",
  difficulty: "easy",
  question: "",
  failed_check: "",
  reason: "",
  attempts: [],
  advisory: [],
  packaged: false,
  decided_at: null,
};
const TASKS = [
  {
    ...TASK,
    id: "t-1",
    place: 1,
    title: "Web orders",
    status: "accepted",
    question: "Which orders came by web?",
    attempts: [
      {
        question: "Which orders came by web?",
        sql: "SELECT id FROM orders WHERE channel = 'Web'",
        error: "",
        checks: [PASSED, { name: "solvers_agree", passed: true, detail: "3 of 3 solver runs returned the reference result." }],
        solver_runs: [{ run: 1, provider: "ollama", model: "qwen3:8b", sql: "SELECT id FROM orders WHERE channel='Web'", outcome: "matches" }],
      },
    ],
    advisory: [{ name: "reads_naturally", passed: true, detail: "It reads as a person would ask it." }],
    packaged: true,
    task_id: "k-1",
    review: "waiting",
    decided_at: "2026-12-08T10:01:00Z",
  },
  {
    ...TASK,
    id: "t-2",
    place: 2,
    title: "<img src=x onerror=alert(1)> Stores",
    shape: "join",
    difficulty: "hard",
    status: "rejected by the checks",
    question: "Which stores?",
    failed_check: "sql_runs",
    reason: 'relation "nowhere" does not exist',
    attempts: [
      { question: "Which stores?", sql: "SELECT x FROM nowhere", error: "", checks: [PASSED, { name: "sql_runs", passed: false, detail: 'relation "nowhere" does not exist' }], solver_runs: [] },
    ],
    decided_at: "2026-12-08T10:02:00Z",
  },
  { ...TASK, id: "t-3", place: 3, title: "Third", status: "pending" },
];
// No model asked yet: what a run's answer carries before any usage is written.
const NO_COST = { currency: "USD", requests: 0, sent: 0, received: 0, cost: "0.00", unpriced: 0, unreported: 0, complete: true, lines: [], for_each_accepted_task: null };
const DETAIL = { ...RUN, tasks: TASKS, cost: NO_COST };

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
  router.push.mockClear();
  params = { workspaceId: "w-1", connectionId: "c-1", runId: "r-1" };
  answers = {
    [`GET ${RUNS}/readiness`]: answer(200, READY),
    [`GET ${ONE}`]: answer(200, { id: "c-1", name: "Warehouse" }),
    "GET /api/workspaces/w-1/settings/models": answer(200, { roles: [], installation: [], offers: OFFERS, local_only: false }),
    [`GET ${RUNS}/r-1`]: answer(200, DETAIL),
  };
  as("editor");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    if (method !== "GET") sent.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(JSON.stringify(found.body), { status: found.status });
  });
});

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

describe("what the run screens say", () => {
  it("never calls a task just rejected, and names a check in words", () => {
    expect(taskLabel({ status: "rejected by the checks" })).toBe("Rejected by the checks");
    expect(taskLabel({ status: "not written" })).toBe("Not written");
    expect(taskLabel({ status: "pending" })).toBe("Not decided yet");
    expect(checkLabel("sql_follows_the_outline")).toBe("SQL follows the outline");
    expect(checkLabel("solvers_agree")).toBe("Solvers agree");
  });

  it("says where a run is and how its tasks ended", () => {
    expect(whereItIs({ ...RUN, status: "queued" })).toBe("Waiting for the runner to take it.");
    expect(whereItIs({ ...RUN, stage: "proposing", found: null, counts: NONE })).toMatch(/^Proposing/);
    expect(whereItIs(RUN)).toBe("Working on task 3 of 3.");
    expect(whereItIs({ ...RUN, cancel_requested: true })).toBe("Stopping before its next attempt at a task.");
    expect(whereItIs({ ...RUN, status: "interrupted" })).toMatch(/What it stored is kept/);
    expect(whereItIs({ ...RUN, status: "finished" })).toBe("");
    expect(countsLine(RUN)).toBe("1 accepted, 1 rejected by the checks, 1 not decided yet");
    expect(countsLine({ ...RUN, counts: NONE })).toBe("No task yet");
    expect(["queued", "running", "interrupted"].every((status) => runUnderWay({ status }))).toBe(true);
    expect(["finished", "failed", "cancelled"].some((status) => runUnderWay({ status }))).toBe(false);
  });
});

describe("the runs of a workspace", () => {
  it("lists every run with its connection and offers a run only where there is a graph", async () => {
    answers["GET /api/workspaces/w-1/runs"] = answer(200, { runs: [{ ...RUN, status: "failed", stopped: "The run was stopped: the author failed 3 times in a row." }] });
    answers["GET /api/workspaces/w-1/connections"] = answer(200, {
      connections: [
        { id: "c-1", name: "Warehouse", graph: { id: "b-1" } },
        { id: "c-2", name: "Ledger", graph: null },
      ],
    });
    open(<Runs />);
    const row = (await screen.findByRole("link", { name: /^Asked for/ })).closest("tr")!;
    expect(row).toHaveTextContent("Warehouse");
    expect(row).toHaveTextContent("Failed");
    expect(row).toHaveTextContent("1 accepted, 1 rejected by the checks, 1 not decided yet");
    expect(row).toHaveTextContent("the author failed 3 times in a row");
    expect(within(row).getByRole("link")).toHaveAttribute("href", "/w/w-1/connections/c-1/runs/r-1");
    expect(screen.getByRole("link", { name: "Start a run" })).toHaveAttribute("href", "/w/w-1/connections/c-1/runs/new");
    expect(screen.getByText("No graph yet: build its graph first")).toBeInTheDocument();
  });

  it("says so when there is no run and no connection", async () => {
    answers["GET /api/workspaces/w-1/runs"] = answer(200, { runs: [] });
    answers["GET /api/workspaces/w-1/connections"] = answer(200, { connections: [] });
    open(<Runs />);
    expect(await screen.findByText("No run has been started in this workspace.")).toBeInTheDocument();
    expect(screen.getByText(/There is no connection yet/)).toBeInTheDocument();
  });

  it("shows a connection's runs on its page, with the way to start one", async () => {
    answers[`GET ${RUNS}`] = answer(200, { runs: [{ ...RUN, status: "finished" }] });
    open(<RunsPanel workspaceId="w-1" connectionId="c-1" hasGraph canChange />);
    expect(await screen.findByText("Finished")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Start a run" })).toHaveAttribute("href", "/w/w-1/connections/c-1/runs/new");
  });
});

describe("starting a run", () => {
  it("says, before anything is sent, which model does each role and what it is sent", async () => {
    open(<StartRun />);
    const sentBox = (await screen.findByRole("heading", { name: "What this run sends, and where" })).closest("section")!;
    expect(sentBox).toHaveTextContent("10 tables and views, 50 columns and 710 stored values");
    const author = within(sentBox).getByRole("rowheader", { name: "Author" }).closest("tr")!;
    expect(author).toHaveTextContent("qwen3:8b");
    expect(author).toHaveTextContent("Stays on this installation (a local model)");
    expect(author).toHaveTextContent("the stored values of their category columns");
    expect(sentBox).toHaveTextContent("Never sent: the values of columns marked as personal data or excluded (1 marked in this graph)");
    expect(sentBox).toHaveTextContent("The names of columns marked as personal data are sent");
    expect(sentBox).toHaveTextContent("Never sent: rows of results");
    expect(within(sentBox).queryByRole("note")).not.toBeInTheDocument();
    expect(sent).toEqual([]);
  });

  it("warns when a role's prompts leave the installation, and says when names are kept", async () => {
    answers[`GET ${RUNS}/readiness`] = answer(200, {
      ...READY,
      names_kept: true,
      roles: [{ role: "designer", ...LOCAL }, { role: "author", provider: "litellm", model: "large", local: false }],
    });
    open(<StartRun />);
    expect(await screen.findByRole("note")).toHaveTextContent("are sent to the model gateway");
    expect(screen.getByRole("rowheader", { name: "Author" }).closest("tr")).toHaveTextContent("Sent to the model gateway");
    expect(screen.getByText(/are kept from every model too, and no task joins on one/)).toBeInTheDocument();
  });

  it("sends what was chosen and goes to the run", async () => {
    answers[`POST ${RUNS}`] = answer(202, { ...DETAIL, id: "r-9", status: "queued" });
    open(<StartRun />);
    const tasks = await screen.findByLabelText("Tasks to propose");
    expect(tasks).toHaveValue("6");
    await userEvent.clear(tasks);
    await userEvent.type(tasks, "4");
    await userEvent.click(screen.getByLabelText(/^Ranking/));
    await userEvent.selectOptions(screen.getByLabelText("Most joins in a task"), "1");
    await userEvent.type(screen.getByLabelText("Seed (optional)"), "11");
    await userEvent.click(screen.getByRole("button", { name: "Start run" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/connections/c-1/runs/r-9"));
    expect(sent).toEqual([
      { method: "POST", path: RUNS, body: { count: 4, shapes: ["filter", "join", "aggregate"], max_joins: 1, repairs: 2, seed: 11, models: {} } },
    ]);
  });

  it("refuses a number of tasks out of bounds or no shape without asking the server, and shows a refusal from it", async () => {
    open(<StartRun />);
    const tasks = await screen.findByLabelText("Tasks to propose");
    await userEvent.clear(tasks);
    await userEvent.type(tasks, "51");
    await userEvent.click(screen.getByRole("button", { name: "Start run" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Ask for between 1 and 50 tasks.");
    await userEvent.clear(tasks);
    await userEvent.type(tasks, "2");
    for (const shape of [/^Filter/, /^Join/, /^Aggregate/, /^Ranking/]) await userEvent.click(screen.getByLabelText(shape));
    await userEvent.click(screen.getByRole("button", { name: "Start run" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Choose at least one shape.");
    expect(sent).toEqual([]);

    await userEvent.click(screen.getByLabelText(/^Filter/));
    answers[`POST ${RUNS}`] = answer(409, { error: { code: "already_running", message: "A run of this connection is already under way." } });
    await userEvent.click(screen.getByRole("button", { name: "Start run" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("A run of this connection is already under way.");
    expect(router.push).not.toHaveBeenCalled();
  });

  it("says first, above the form, why a run may not start and how to mend it", async () => {
    answers[`GET ${RUNS}/readiness`] = answer(200, {
      ...READY,
      can_start: false,
      code: "decisions_waiting",
      reason: "2 decisions are not in the graph yet. Build the graph again, so that tasks are made from what was decided.",
    });
    open(<StartRun />);
    const note = await screen.findByRole("note");
    expect(note).toHaveTextContent("A run cannot start now. 2 decisions are not in the graph yet.");
    expect(screen.getByRole("link", { name: "Go to the connection to build its graph" })).toHaveAttribute("href", "/w/w-1/connections/c-1");
    expect(screen.queryByRole("button", { name: "Start run" })).not.toBeInTheDocument();
    // Before the first field: nobody fills the form in to learn at its end that it cannot be sent.
    const first = screen.getByLabelText("Tasks to propose");
    expect(note.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText("A run cannot start now, for the reason at the top of this page.")).toBeInTheDocument();
  });

  it("says no runner has reported its models, and offers a viewer no button", async () => {
    answers[`GET ${RUNS}/readiness`] = answer(200, { ...READY, can_start: false, code: "no_runner", reason: "No service that generates tasks has started on this installation.", roles: [] });
    const first = open(<StartRun />);
    expect(await screen.findByText(/no runner has reported them/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start run" })).not.toBeInTheDocument();
    first.unmount();

    answers[`GET ${RUNS}/readiness`] = answer(200, READY);
    as("viewer");
    open(<StartRun />);
    expect(await screen.findByText("An editor or an owner of this workspace can start a run.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start run" })).not.toBeInTheDocument();
  });
});

describe("what a run starts with, and its own models", () => {
  it("begins with the workspace's defaults", async () => {
    answers[`GET ${RUNS}/readiness`] = answer(200, {
      ...READY,
      defaults: { count: 12, shapes: ["filter", "ranking"], max_joins: 1, repairs: 0 },
    });
    open(<StartRun />);
    expect(await screen.findByLabelText("Tasks to propose")).toHaveValue("12");
    expect(screen.getByLabelText(/^Filter/)).toBeChecked();
    expect(screen.getByLabelText(/^Join/)).not.toBeChecked();
    expect(screen.getByLabelText(/^Ranking/)).toBeChecked();
    expect(screen.getByLabelText("Most joins in a task")).toHaveValue("1");
    expect(screen.getByLabelText("Repairs allowed")).toHaveValue("0");
  });

  it("lets an editor do a role with another model for this run, says where its prompts then go, and sends it", async () => {
    answers[`POST ${RUNS}`] = answer(202, { ...DETAIL, id: "r-9", status: "queued" });
    open(<StartRun />);
    const author = await screen.findByLabelText("Model for the author, for this run");
    expect(author).toHaveValue("");
    expect(within(author).getByRole("option", { name: "qwen3:8b (the installation's)" })).toBeInTheDocument();
    const row = author.closest("tr")!;
    expect(row).toHaveTextContent("Stays on this installation");
    expect(screen.queryByRole("note")).not.toBeInTheDocument();

    await userEvent.selectOptions(author, "litellm\nbig");
    expect(row).toHaveTextContent("Sent to the model gateway");
    expect(screen.getByRole("note")).toHaveTextContent("are sent to the model gateway");
    expect(screen.getByText(/A model chosen here is for this run only/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Start run" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/connections/c-1/runs/r-9"));
    expect(sent.at(-1)?.body?.models).toEqual({ author: { provider: "litellm", model: "big" } });
  });

  it("says whose choice a role's model is before the run changes it", async () => {
    const roles = READY.roles.map((r) => (r.role === "author" ? { ...r, model: "smaller", chosen: true } : { ...r, chosen: false }));
    answers[`GET ${RUNS}/readiness`] = answer(200, { ...READY, roles });
    open(<StartRun />);
    const author = await screen.findByLabelText("Model for the author, for this run");
    expect(within(author).getByRole("option", { name: "smaller (the workspace's)" })).toBeInTheDocument();
    const solver = screen.getByLabelText("Model for the solver, for this run");
    expect(within(solver).getByRole("option", { name: "qwen3:8b (the installation's)" })).toBeInTheDocument();
  });

  it("offers only local models where the workspace keeps everything on the installation, and none to a viewer", async () => {
    answers[`GET ${RUNS}/readiness`] = answer(200, { ...READY, local_only: true });
    const first = open(<StartRun />);
    const author = await screen.findByLabelText("Model for the author, for this run");
    expect(within(author).queryByRole("option", { name: "big" })).not.toBeInTheDocument();
    expect(within(author).getByRole("option", { name: "smaller" })).toBeInTheDocument();
    expect(screen.getByText(/so only local models are offered/)).toBeInTheDocument();
    first.unmount();

    as("viewer");
    open(<StartRun />);
    expect(await screen.findByText("An editor or an owner of this workspace can start a run.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Model for the author, for this run")).not.toBeInTheDocument();
  });
});

describe("a run", () => {
  it("shows where it is, what was asked, what proposing found, and each task as it ended", async () => {
    open(<RunPage />);
    expect(await screen.findByText("Working on task 3 of 3.")).toBeInTheDocument();
    expect(screen.getByText("Running")).toBeInTheDocument();
    expect(screen.getByText(/3 tasks; Filter, Join; at most 2 joins; 2 repairs/)).toBeInTheDocument();
    const author = screen.getByRole("rowheader", { name: "Author" }).closest("tr")!;
    expect(within(author).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(["qwen3:8b", "ollama"]);
    // The outcomes as figures; a count of nothing is left out, as in the sentence.
    const outcome = screen.getByLabelText("What became of its tasks");
    expect([...outcome.querySelectorAll(".tile")].map((tile) => tile.textContent)).toEqual([
      "Accepted1",
      "Rejected by the checks1",
      "Not decided yet1",
    ]);
    expect(screen.getByRole("progressbar", { name: "Tasks decided" })).toHaveAttribute("value", "2");
    expect(screen.getByText("No model has been asked for this run yet, so nothing is counted.")).toBeInTheDocument();
    expect(screen.getByText(/6 outlines drawn from the graph, 1 more dropped as repeats; 3 proposed as tasks/)).toBeInTheDocument();
    expect(screen.getByText("Nobody counts these.")).toBeInTheDocument();
    // Outlines tried against the database and dropped before any model was asked (docs/product/R17.md).
    expect(screen.getByText(/tried against the database before a model was asked about it; 1 dropped/)).toBeInTheDocument();
    expect(screen.getByText("1 dropped when their own query was tried against the database")).toBeInTheDocument();
    expect(screen.getByText("Tried against the database: The query returns no rows.")).toBeInTheDocument();
    expect(screen.getByText("1 accepted, 1 rejected by the checks, 1 not decided yet.")).toBeInTheDocument();
    expect(screen.getByText(/evidence that the question can be answered and read one way, not proof/)).toBeInTheDocument();

    const refused = screen.getByText("Rejected by the checks: SQL runs").closest("details")!;
    expect(refused).toHaveTextContent('relation "nowhere" does not exist');
    expect(refused).toHaveTextContent("SELECT x FROM nowhere");
    expect(refused).toHaveTextContent("Failed: SQL runs");
    expect(refused).toHaveTextContent("A check refused the SQL, and the repairs allowed did not mend it.");
    const accepted = screen.getByText("Web orders").closest("details")!;
    expect(accepted).toHaveTextContent("Accepted");
    expect(accepted).toHaveTextContent("Run 1: matches");
    expect(accepted).toHaveTextContent("Notes that decided nothing");
    expect(within(accepted).getByRole("link", { name: "Open the task" })).toHaveAttribute("href", "/w/w-1/tasks/k-1");
    expect(accepted).toHaveTextContent("Waiting for review");
    expect(screen.getByText("Third").closest("details")).toHaveTextContent("Not decided yet");
  });

  it("shows what a model wrote as text", async () => {
    const { container } = open(<RunPage />);
    expect(await screen.findByText("<img src=x onerror=alert(1)> Stores")).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });

  it("lets an editor cancel a running run", async () => {
    answers[`POST ${RUNS}/r-1/cancel`] = answer(200, { ...DETAIL, cancel_requested: true });
    open(<RunPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Cancel run" }));
    await waitFor(() => expect(sent).toEqual([{ method: "POST", path: `${RUNS}/r-1/cancel`, body: undefined }]));
    expect(screen.queryByRole("button", { name: "Carry on" })).not.toBeInTheDocument();
  });

  it("offers to carry an interrupted run on, and says it was sent", async () => {
    answers[`GET ${RUNS}/r-1`] = answer(200, { ...DETAIL, status: "interrupted" });
    answers[`POST ${RUNS}/r-1/carry-on`] = answer(202, { ...DETAIL, status: "interrupted" });
    open(<RunPage />);
    expect(await screen.findByText("Interrupted")).toBeInTheDocument();
    expect(screen.getByText(/What it stored is kept/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Carry on" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Sent to the runner.");
    expect(sent).toEqual([{ method: "POST", path: `${RUNS}/r-1/carry-on`, body: undefined }]);
  });

  it("says what it cost by model, for each accepted task, and what is not in the figure", async () => {
    const line = { provider: "ollama", model: "qwen3:8b", requests: 21, sent: 8903, received: 910, cost: "0.001881", unpriced: 0, unreported: 0, complete: true };
    const whole = { ...NO_COST, ...line, lines: [line], for_each_accepted_task: "0.000627" };
    answers[`GET ${RUNS}/r-1`] = answer(200, { ...DETAIL, status: "finished", cost: whole });
    const first = open(<RunPage />);
    const cost = await screen.findByRole("region", { name: "What it cost" });
    expect(cost).toHaveTextContent("0.001881 USD · 0.000627 USD for each accepted task");
    expect(within(cost).getByRole("row", { name: /qwen3:8b \(ollama\) 21 8,903 910 0.001881 USD/ })).toBeInTheDocument();
    expect(cost).toHaveTextContent("It is not a provider's bill");
    first.unmount();

    // Part of it could not be costed: the figure is a floor, the model with no price is not shown as free,
    // and no figure for each accepted task is given.
    const unpriced = { ...line, model: "other", requests: 4, cost: "0.00", unpriced: 4, complete: false };
    const partly = { ...whole, requests: 25, unpriced: 4, unreported: 1, complete: false, lines: [line, unpriced], for_each_accepted_task: null };
    answers[`GET ${RUNS}/r-1`] = answer(200, { ...DETAIL, status: "finished", cost: partly });
    open(<RunPage />);
    const floor = await screen.findByRole("region", { name: "What it cost" });
    expect(floor).toHaveTextContent("at least 0.001881 USD");
    expect(floor).not.toHaveTextContent("for each accepted task");
    expect(within(floor).getByRole("row", { name: /other \(ollama\) 4 .* Not known/ })).toBeInTheDocument();
    expect(floor).toHaveTextContent("4 requests went to a model with no price, so what they cost is not known.");
    expect(floor).toHaveTextContent("1 request came back with no token count, and is in no total.");
  });

  it("offers to carry on a run that stopped at the limit, and shows the refusal while the limit still stops it", async () => {
    const stopped = { ...DETAIL, status: "stopped", stopped: "Stopped before its next task. This workspace's limit for the month is 5.00 USD, and 5.20 USD has been spent." };
    answers[`GET ${RUNS}/r-1`] = answer(200, stopped);
    answers[`POST ${RUNS}/r-1/carry-on`] = answer(409, { error: { code: "cost_limit_reached", message: "This workspace's limit for the month is 5.00 USD, and 5.20 USD has been spent." } });
    const first = open(<RunPage />);
    expect(await screen.findByText("Stopped at the limit")).toBeInTheDocument();
    expect(screen.getByText(/Stopped before its next task/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Settings, Cost" })).toHaveAttribute("href", "/w/w-1/settings/cost");
    expect(screen.queryByRole("button", { name: "Cancel run" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Carry on" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("limit for the month is 5.00 USD");
    first.unmount();

    answers[`POST ${RUNS}/r-1/carry-on`] = answer(202, { ...DETAIL, status: "queued", stopped: "" });
    const second = open(<RunPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Carry on" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Queued again.");
    second.unmount();

    as("viewer");
    open(<RunPage />);
    expect(await screen.findByText("Stopped at the limit")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Carry on" })).not.toBeInTheDocument();
  });

  it("shows why a run stopped, and a refusal to carry on", async () => {
    answers[`GET ${RUNS}/r-1`] = answer(200, { ...DETAIL, status: "interrupted" });
    answers[`POST ${RUNS}/r-1/carry-on`] = answer(503, { error: { code: "queue_unavailable", message: "The run could not be carried on: the job queue is not answering." } });
    const first = open(<RunPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Carry on" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the job queue is not answering");
    first.unmount();

    answers[`GET ${RUNS}/r-1`] = answer(200, { ...DETAIL, status: "failed", stopped: "The run was stopped: the author failed 3 times in a row: no model answered." });
    open(<RunPage />);
    expect(await screen.findByText(/the author failed 3 times in a row: no model answered/)).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel run" })).not.toBeInTheDocument();
  });

  it("gives a viewer everything to read and nothing to press, and says not found for a run that is not there", async () => {
    as("viewer");
    const first = open(<RunPage />);
    expect(await screen.findByText("Working on task 3 of 3.")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    first.unmount();

    answers[`GET ${RUNS}/r-1`] = answer(404, { error: { code: "not_found", message: "Not found." } });
    open(<RunPage />);
    expect(await screen.findByRole("heading", { name: "Not found" })).toBeInTheDocument();
  });

  it("says a run that has not been taken up is waiting, with no task yet", async () => {
    answers[`GET ${RUNS}/r-1`] = answer(200, { ...DETAIL, status: "queued", stage: "proposing", found: null, counts: NONE, models: [], tasks: [] });
    open(<RunPage />);
    expect(await screen.findByText("Waiting for the runner to take it.")).toBeInTheDocument();
    expect(screen.getByText("Not recorded until a runner takes the run.")).toBeInTheDocument();
    expect(screen.getByText("There are none until proposing is done.")).toBeInTheDocument();
  });
});
