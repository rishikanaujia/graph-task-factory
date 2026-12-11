// The evaluation screens, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ComparePage from "@/app/w/[workspaceId]/evaluations/[evaluationId]/compare/[otherId]/page";
import EvaluationPage from "@/app/w/[workspaceId]/evaluations/[evaluationId]/page";
import Evaluations from "@/app/w/[workspaceId]/evaluations/page";
import EvaluatePage from "@/app/w/[workspaceId]/tasks/sets/[setId]/versions/[number]/evaluate/page";
import VersionPage from "@/app/w/[workspaceId]/tasks/sets/[setId]/versions/[number]/page";
import { SessionProvider } from "@/components/session";

const router = { replace: vi.fn(), push: vi.fn() };
let params: Record<string, string> = {};

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => params,
  useSelectedLayoutSegment: () => "evaluations",
}));

const ALL = "/api/workspaces/w-1/evaluations";
const ONE = `${ALL}/e-1`;
const VERSION = "/api/workspaces/w-1/task-sets/s-1/versions/1";
const OF_VERSION = `${ALL}?task_set=s-1&version=1`;
const SMALL = { provider: "ollama", model: "small" };
const SOLVERS = [
  { number: 0, show: "schema only", ...SMALL, solved: 1, attempted: 2 },
  { number: 1, show: "grounded", ...SMALL, solved: 2, attempted: 2 },
];
const EVALUATION = {
  id: "e-1",
  connection_id: "c-1",
  connection_name: "Warehouse",
  set_id: "s-1",
  set_name: "Baseline",
  version: 1,
  fingerprint: "f".repeat(64),
  status: "finished",
  stage: "working",
  stopped: "",
  cancel_requested: false,
  requested_at: "2026-12-09T10:00:00Z",
  requested_by: "Ada",
  started_at: "2026-12-09T10:00:01Z",
  finished_at: "2026-12-09T10:01:00Z",
  graph_built_at: "2026-12-09T09:00:00Z",
  solvers: SOLVERS,
  tasks: 3,
  judged: 2,
  not_judged: 1,
  pending: 0,
};
const RESULTS = [
  { place: 1, task_id: "k-1", title: "Orders by store", shape: "join", difficulty: "medium", standing: "judged", reason: "", attempts: [{ solver: 0, solved: true, outcome: "exact" }, { solver: 1, solved: true, outcome: "exact" }] },
  { place: 2, task_id: "k-2", title: "<i>Regions</i>", shape: "filter", difficulty: "easy", standing: "not_judged", reason: "Its data has changed: its reference SQL no longer returns the recorded result.", attempts: [] },
  { place: 3, task_id: "k-3", title: "Returns", shape: "aggregate", difficulty: "easy", standing: "judged", reason: "", attempts: [{ solver: 0, solved: false, outcome: "a different result" }, { solver: 1, solved: true, outcome: "exact" }] },
];
const NO_COST = { currency: "USD", requests: 0, sent: 0, received: 0, cost: "0.00", unpriced: 0, unreported: 0, complete: true, lines: [], for_each_accepted_task: null };
const DETAIL = { ...EVALUATION, results: RESULTS, cost: NO_COST };
const TASK = {
  place: 3,
  task_id: "k-3",
  title: "Returns",
  question: "How many returns were <b>made</b>?",
  question_problem: "",
  standing: "judged",
  reason: "",
  attempts: [
    { solver: 0, solved: false, outcome: "a different result", sql: "SELECT '<img src=x>' FROM returns", tables_shown: ["orders", "stores"], reference_tables_shown: false, ...SMALL, decided_at: "2026-12-09T10:00:30Z" },
    { solver: 1, solved: true, outcome: "exact", sql: "SELECT COUNT(*) FROM returns", tables_shown: ["returns"], reference_tables_shown: true, ...SMALL, decided_at: "2026-12-09T10:00:40Z" },
  ],
};
const FORM = {
  can_start: true,
  code: "",
  reason: "",
  ways: ["schema only", "schema with values", "grounded"],
  max_solvers: 6,
  solvers: [
    { show: "schema only", ...SMALL },
    { show: "schema with values", ...SMALL },
    { show: "grounded", ...SMALL },
  ],
  offers: [
    { provider: "litellm", local: false, models: ["big"], problem: "" },
    { provider: "ollama", local: true, models: ["small", "smaller"], problem: "" },
  ],
  local_only: false,
  tasks: 40,
  graph_built_at: "2026-12-09T09:00:00Z",
};
const OTHER = { ...EVALUATION, id: "e-2", requested_at: "2026-12-09T12:00:00Z", solvers: [{ number: 0, show: "grounded", provider: "litellm", model: "big", solved: 1, attempted: 2 }] };
const COMPARE = {
  first: EVALUATION,
  second: OTHER,
  same_graph: false,
  left_out: 1,
  pairs: [
    { first: 0, second: 0, both: 0, first_only: 1, second_only: 1, neither: 0 },
    { first: 1, second: 0, both: 1, first_only: 1, second_only: 0, neither: 0 },
  ],
  tasks: [
    { place: 1, task_id: "k-1", title: "Orders by store", first_standing: "judged", second_standing: "judged", first: [true, true], second: [false] },
    { place: 2, task_id: "k-2", title: "<i>Regions</i>", first_standing: "not_judged", second_standing: "judged", first: [null, null], second: [true] },
    { place: 3, task_id: "k-3", title: "Returns", first_standing: "judged", second_standing: "judged", first: [false, true], second: [true] },
  ],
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
  params = { workspaceId: "w-1", evaluationId: "e-1", otherId: "e-2", setId: "s-1", number: "1" };
  answers = {
    [`GET ${ALL}`]: answer(200, { evaluations: [EVALUATION] }),
    [`GET ${OF_VERSION}`]: answer(200, { evaluations: [EVALUATION, OTHER] }),
    [`GET ${ONE}`]: answer(200, DETAIL),
    [`GET ${ONE}/tasks/3`]: answer(200, TASK),
    [`GET ${VERSION}/evaluation-form`]: answer(200, FORM),
    [`GET ${ONE}/compare/e-2`]: answer(200, COMPARE),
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

describe("the evaluations of a workspace", () => {
  it("lists each with its version, how it stands and each solver's figure over the tasks judged", async () => {
    open(<Evaluations />);
    const row = (await screen.findByRole("link", { name: /^Asked for/ })).closest("tr")!;
    expect(row).toHaveTextContent("Baseline, version 1");
    expect(row).toHaveTextContent("Finished");
    expect(row).toHaveTextContent("2 judged; 1 not judged");
    expect(row).toHaveTextContent("1 of 2 Schema only, small");
    expect(row).toHaveTextContent("2 of 2 Grounded, small");
    expect(screen.getByRole("columnheader", { name: "Solved, of the tasks judged" })).toBeInTheDocument();
    expect(screen.getByText(/It says how these solvers did on these tasks on that day, and no more/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Task sets" })).toHaveAttribute("href", "/w/w-1/tasks/sets");
  });

  it("says so when there is none, and how one is started", async () => {
    answers[`GET ${ALL}`] = answer(200, { evaluations: [] });
    open(<Evaluations />);
    expect(await screen.findByText(/^No evaluation has been started in this workspace\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to task sets" })).toHaveAttribute("href", "/w/w-1/tasks/sets");
    expect(screen.getByText(/open a version of a task set and choose/)).toBeInTheDocument();
  });
});

describe("starting an evaluation", () => {
  it("begins with the three ways of showing, says how many questions will be asked, and starts", async () => {
    answers[`POST ${VERSION}/evaluations`] = answer(202, { ...DETAIL, id: "e-9" });
    open(<EvaluatePage />);
    expect(await screen.findByRole("group", { name: "Solver 3" })).toBeInTheDocument();
    expect(screen.getByText(/The version holds 40 tasks/)).toHaveTextContent("at most 120 questions to a model");
    expect(screen.getByText(/a task whose data has changed since it was validated is not judged/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Remove solver 2" }));
    expect(screen.getByText(/The version holds 40 tasks/)).toHaveTextContent("at most 80 questions");
    const second = screen.getByRole("group", { name: "Solver 2" });
    await userEvent.selectOptions(within(second).getByLabelText("Model"), "big");
    await userEvent.click(screen.getByRole("button", { name: "Start the evaluation" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/evaluations/e-9"));
    expect(sent).toEqual([
      {
        method: "POST",
        path: `${VERSION}/evaluations`,
        body: { solvers: [{ show: "schema only", ...SMALL }, { show: "grounded", provider: "litellm", model: "big" }] },
      },
    ]);
  });

  it("adds a solver up to the most allowed, and will not start with one chosen twice", async () => {
    answers[`GET ${VERSION}/evaluation-form`] = answer(200, { ...FORM, max_solvers: 4 });
    open(<EvaluatePage />);
    await userEvent.click(await screen.findByRole("button", { name: "Add a solver" }));
    expect(screen.getByRole("group", { name: "Solver 4" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add a solver" })).not.toBeInTheDocument();
    // The one added is grounded on the same model as the third: the same solver twice.
    expect(screen.getByRole("alert")).toHaveTextContent("The same solver is chosen twice");
    expect(screen.getByRole("button", { name: "Start the evaluation" })).toBeDisabled();
    await userEvent.selectOptions(within(screen.getByRole("group", { name: "Solver 4" })).getByLabelText("Model"), "smaller");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start the evaluation" })).toBeEnabled();
  });

  it("says what stops it starting, shows a refusal, and offers only local models where the workspace says so", async () => {
    answers[`GET ${VERSION}/evaluation-form`] = answer(200, {
      ...FORM,
      can_start: false,
      code: "decisions_waiting",
      reason: "2 decisions are not in the graph yet. Build the graph again, so that what was decided is in it.",
      local_only: true,
    });
    const first = open(<EvaluatePage />);
    expect(await screen.findByRole("note")).toHaveTextContent("An evaluation cannot start now. 2 decisions are not in the graph yet.");
    expect(screen.getByRole("button", { name: "Start the evaluation" })).toBeDisabled();
    const models = within(screen.getByRole("group", { name: "Solver 1" })).getByLabelText("Model");
    expect(within(models).getAllByRole("option").map((o) => o.textContent)).toEqual(["small", "smaller"]);
    first.unmount();

    answers[`GET ${VERSION}/evaluation-form`] = answer(200, FORM);
    answers[`POST ${VERSION}/evaluations`] = refusal(409, "already_evaluating", "An evaluation of this connection is already under way.");
    open(<EvaluatePage />);
    await userEvent.click(await screen.findByRole("button", { name: "Start the evaluation" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already under way");
    expect(router.push).not.toHaveBeenCalled();
  });

  it("shows a viewer what would be asked and gives no way to start", async () => {
    as("viewer");
    open(<EvaluatePage />);
    expect(await screen.findByText("An editor or an owner of this workspace can start an evaluation.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start the evaluation" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Remove solver/ })).not.toBeInTheDocument();
  });
});

describe("an evaluation", () => {
  it("shows each solver's figure over the tasks judged, and each task with a mark for each solver", async () => {
    const { container } = open(<EvaluationPage />);
    expect(await screen.findByRole("heading", { name: "Solved, of the tasks judged" })).toBeInTheDocument();
    const grounded = screen.getByRole("rowheader", { name: "Grounded" }).closest("tr")!;
    expect(grounded).toHaveTextContent("2 of 2");
    expect(screen.getByText(/Of the version's 3 tasks: 2 judged; 1 not judged\./)).toHaveTextContent(
      "it is not a measure of a model, and a task no solver solved may be a hard task or a poor one",
    );
    const third = screen.getByText("Returns").closest("summary")!;
    expect(third).toHaveTextContent("Schema only, small: Not solved");
    expect(third).toHaveTextContent("Grounded, small: Solved");
    const second = screen.getByText("<i>Regions</i>").closest("details")!;
    expect(second).toHaveTextContent("Not judged");
    expect(second).toHaveTextContent("Its data has changed");
    expect(second).toHaveTextContent("No solver was asked about it, and it is left out of every figure.");
    expect(container.querySelector("summary i")).toBeNull();
    expect(screen.getByRole("link", { name: "Baseline, version 1" })).toHaveAttribute("href", "/w/w-1/tasks/sets/s-1/versions/1");
    // Finished: nothing to cancel or carry on.
    expect(screen.queryByRole("button", { name: /Cancel|Carry on/ })).not.toBeInTheDocument();
  });

  it("opens a task to the question, each solver's SQL as text, and what each was shown", async () => {
    const { container } = open(<EvaluationPage />);
    await userEvent.click(await screen.findByText("Returns"));
    expect(await screen.findByText("How many returns were <b>made</b>?", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("SELECT '<img src=x>' FROM returns")).toBeInTheDocument();
    expect(container.querySelector("img, b")).toBeNull();
    const wrong = screen.getByRole("region", { name: "Schema only, small" });
    expect(wrong).toHaveTextContent("Not solved");
    expect(wrong).toHaveTextContent("Outcome: a different result.");
    expect(wrong).toHaveTextContent("Shown 2 tables: orders, stores. The tables the task reads were not all among them.");
    expect(screen.getByRole("region", { name: "Grounded, small" })).not.toHaveTextContent("were not all among them");
    expect(screen.getByRole("link", { name: "Open the task" })).toHaveAttribute("href", "/w/w-1/tasks/k-3");
    expect(screen.getByText(/No solver was shown either/)).toBeInTheDocument();
  });

  it("says what asking its solvers cost, and carries on one that stopped at the limit", async () => {
    const line = { provider: "ollama", model: "small", requests: 6, sent: 6000, received: 600, cost: "0.50", unpriced: 0, unreported: 0, complete: true };
    const stopped = { ...DETAIL, status: "stopped", stopped: "Stopped before its next task. This workspace's limit for the month is 1.00 USD.", cost: { ...NO_COST, ...line, lines: [line] } };
    answers[`GET ${ONE}`] = answer(200, stopped);
    answers[`POST ${ONE}/carry-on`] = answer(202, { ...stopped, status: "queued", stopped: "" });
    open(<EvaluationPage />);
    const cost = await screen.findByRole("region", { name: "What it cost" });
    expect(cost).toHaveTextContent("0.50 USD");
    expect(within(cost).getByRole("row", { name: /small \(ollama\) 6 6,000 600 0.50 USD/ })).toBeInTheDocument();
    expect(screen.getByText("Stopped at the limit")).toBeInTheDocument();
    expect(screen.getByText(/It did not go to its end/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Carry on" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Queued again.");
    expect(sent).toEqual([{ method: "POST", path: `${ONE}/carry-on`, body: undefined }]);
  });

  it("says where a running one has got to and lets an editor cancel it; an interrupted one is carried on", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...DETAIL, status: "running", pending: 1, judged: 1, finished_at: null });
    answers[`POST ${ONE}/cancel`] = answer(200, { ...DETAIL, status: "cancelled", stopped: "Cancelled." });
    const first = open(<EvaluationPage />);
    expect(await screen.findByText("2 of 3 tasks looked at.")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Tasks looked at" })).toHaveAttribute("value", "2");
    expect(screen.queryByRole("heading", { name: "Compare" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Cancel evaluation" }));
    await waitFor(() => expect(sent).toEqual([{ method: "POST", path: `${ONE}/cancel`, body: undefined }]));
    first.unmount();

    answers[`GET ${ONE}`] = answer(200, { ...DETAIL, status: "interrupted", pending: 1, finished_at: null });
    answers[`POST ${ONE}/carry-on`] = refusal(503, "queue_unavailable", "The evaluation could not be carried on: the job queue is not answering.");
    open(<EvaluationPage />);
    expect(await screen.findByText(/carrying it on asks only what has no answer yet/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Carry on" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the job queue is not answering");
  });

  it("says that one which did not go to its end is of part of the version, with why it stopped", async () => {
    answers[`GET ${ONE}`] = answer(200, {
      ...DETAIL,
      status: "failed",
      stopped: "This version cannot be evaluated whole: the package of task 2 is not as the version recorded it.",
    });
    open(<EvaluationPage />);
    expect(await screen.findByText(/the package of task 2 is not as the version recorded it/)).toBeInTheDocument();
    expect(screen.getByText(/its figures are of part of the version and it is not compared with another/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Compare" })).not.toBeInTheDocument();
  });

  it("downloads its results, offers the other finished evaluations of its version to compare with, and gives a viewer nothing to change", async () => {
    as("viewer");
    answers[`GET ${ONE}`] = answer(200, { ...DETAIL, status: "finished" });
    answers[`GET ${ONE}/download`] = answer(200, "{}", { "content-disposition": 'attachment; filename="baseline-v1-evaluation-e1.json"' });
    open(<EvaluationPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Download results" }));
    await waitFor(() => expect(saved).toEqual(["baseline-v1-evaluation-e1.json"]));
    const choice = screen.getByLabelText("With another evaluation of this version");
    expect(within(choice).getAllByRole("option").map((o) => o.textContent)).toEqual(["9 Dec 2026, 12:00 UTC: Grounded, big"]);
    await userEvent.click(screen.getByRole("button", { name: "Compare" }));
    expect(router.push).toHaveBeenCalledWith("/w/w-1/evaluations/e-1/compare/e-2");
    expect(screen.queryByRole("button", { name: /Cancel|Carry on/ })).not.toBeInTheDocument();
  });

  it("says there is nothing to compare with when it is the only finished evaluation of its version", async () => {
    answers[`GET ${OF_VERSION}`] = answer(200, { evaluations: [EVALUATION, { ...OTHER, status: "cancelled" }] });
    open(<EvaluationPage />);
    expect(await screen.findByText(/There is no other finished evaluation of this version to compare with/)).toBeInTheDocument();
  });
});

describe("two evaluations compared", () => {
  it("starts with solvers shown the database the same way, counted over the tasks judged in both", async () => {
    const { container } = open(<ComparePage />);
    expect(await screen.findByRole("heading", { name: "Two evaluations compared" })).toBeInTheDocument();
    expect(screen.getByLabelText("Of the first")).toHaveValue("1");
    const counts = within(screen.getByRole("table", { name: "Tasks judged in both evaluations" })).getAllByRole("cell");
    expect(counts.map((c) => c.textContent)).toEqual(["1", "1", "0", "0"]);
    expect(screen.getByText("1 task was not judged in one of the two, and is left out of these counts.")).toBeInTheDocument();
    expect(screen.getByText(/They showed their solvers different builds of the graph/)).toHaveTextContent(
      "some of the difference is chance",
    );
    const rows = screen.getAllByRole("row").filter((r) => within(r).queryByRole("rowheader"));
    expect(rows.map((r) => r.textContent)).toEqual([
      "1. Orders by storeSolvedNot solved",
      "2. <i>Regions</i>Not judgedSolved",
      "3. ReturnsSolvedSolved",
    ]);
    expect(container.querySelector("th i")).toBeNull();
  });

  it("counts another pair when another solver is chosen", async () => {
    open(<ComparePage />);
    await userEvent.selectOptions(await screen.findByLabelText("Of the first"), "0");
    const counts = within(screen.getByRole("table", { name: "Tasks judged in both evaluations" })).getAllByRole("cell");
    expect(counts.map((c) => c.textContent)).toEqual(["0", "1", "1", "0"]);
    expect(screen.getByRole("columnheader", { name: "First: Schema only, small" })).toBeInTheDocument();
  });

  it("says why two cannot be compared", async () => {
    answers[`GET ${ONE}/compare/e-2`] = refusal(409, "not_comparable", "These two evaluations are of different versions. Only two of the same version are compared: they are of the same tasks.");
    open(<ComparePage />);
    expect(await screen.findByRole("heading", { name: "These two cannot be compared" })).toBeInTheDocument();
    expect(screen.getByText(/are of different versions/)).toBeInTheDocument();
  });
});

describe("a version's evaluations", () => {
  it("lists the evaluations made of a version on its page, with the way to make another", async () => {
    answers[`GET ${VERSION}`] = answer(200, {
      number: 1, note: "", tasks: 1, fingerprint: "a".repeat(64), frozen_at: "2026-12-08T13:00:00Z", frozen_by: "Ada",
      set_id: "s-1", set_name: "Baseline", set_name_now: "Baseline", connection_id: "c-1", connection_name: "Warehouse",
      items: [{ place: 1, task_id: "k-1", title: "Orders by store", shape: "join", difficulty: "medium", revision: 1, result_fingerprint: "r", content_fingerprint: "c", data_state: "unchanged", standing_now: "approved", current_revision: 1 }],
    });
    open(<VersionPage />);
    expect(await screen.findByRole("heading", { name: "Evaluations of this version" })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /^Asked for/ }).map((l) => l.getAttribute("href"))).toEqual([
      "/w/w-1/evaluations/e-1",
      "/w/w-1/evaluations/e-2",
    ]);
    expect(screen.getByRole("link", { name: "Evaluate this version" })).toBeInTheDocument();
  });
});
