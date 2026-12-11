// How a task's data stands, checking again and re-validating, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import EditTaskPage from "@/app/w/[workspaceId]/tasks/[taskId]/edit/page";
import TaskPage from "@/app/w/[workspaceId]/tasks/[taskId]/page";
import Tasks from "@/app/w/[workspaceId]/tasks/page";
import TaskSetPage from "@/app/w/[workspaceId]/tasks/sets/[setId]/page";
import { SessionProvider } from "@/components/session";
import { checkAskedBy, checkSays, dataLabel, dataWhen } from "@/lib/dataChecks";
import { originLabel, whyLabel } from "@/lib/edits";

const router = { replace: vi.fn(), push: vi.fn() };
let params: Record<string, string> = {};

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => params,
  useSelectedLayoutSegment: () => "tasks",
}));

const LIST = "/api/workspaces/w-1/tasks";
const ONE = `${LIST}/k-1`;
const CHECKS = "/api/workspaces/w-1/connections/c-1/data-checks";
const SET = "/api/workspaces/w-1/task-sets/s-1";
const STALE = "Its reference SQL no longer returns the result it was validated with.";
const SUMMARY = {
  id: "k-1",
  connection_id: "c-1",
  connection_name: "Warehouse",
  run_id: "r-1",
  title: "Orders by <b>store</b>",
  shape: "join",
  difficulty: "medium",
  tables: ["orders", "stores"],
  revision: 1,
  standing: "approved",
  created_at: "2026-12-08T10:00:00Z",
  reviewed_at: "2026-12-08T11:00:00Z",
  reviewed_by: "Ada",
  data: "answers",
  data_checked_at: "2026-12-09T09:00:00Z",
};
const STALE_SUMMARY = { ...SUMMARY, id: "k-2", title: "Regions", data: "stale" };
const UNCHECKED = { ...SUMMARY, id: "k-3", title: "Returns", data: "not_checked", data_checked_at: null };
const COUNTS = { waiting: 0, approved: 3, rejected: 0 };
const DATA_COUNTS = { answers: 1, stale: 1, not_checked: 1 };
const CHECK = {
  id: "d-1",
  connection_id: "c-1",
  status: "finished",
  stopped: "",
  origin: "person",
  requested_by: "Ada",
  requested_at: "2026-12-09T09:00:00Z",
  finished_at: "2026-12-09T09:00:02Z",
  task_id: null,
  tasks: 3,
  answers: 1,
  stale: 1,
  not_checked: 1,
};
const CAN_CHECK = { checks: [CHECK], can_start: true, code: "", reason: "", tasks: 3 };
const FOUND_STALE = { standing: "stale", reason: STALE, changed: [{ table: "orders", how: "its row count changed" }], checked_at: "2026-12-09T09:00:00Z", origin: "person" };
const ANSWERED = { standing: "answers", reason: "", changed: [], checked_at: "2026-12-08T09:00:00Z", origin: "build" };
const TASK = {
  ...SUMMARY,
  result_fingerprint: "r1",
  snapshot: "s-1",
  package: null,
  package_problem: "Not read here.",
  graph: null,
  graph_problem: "",
  reviews: [],
  rejection_reasons: ["sql_wrong", "other"],
  sets: [],
  revisions: 1,
  edited: false,
  origin: "generated",
  left_outline: false,
  refused_before: 0,
  refused_by_solvers: 0,
  data_check: ANSWERED,
  data_checks: [ANSWERED],
};
const STALE_TASK = { ...TASK, data: "stale", data_check: FOUND_STALE, data_checks: [FOUND_STALE, ANSWERED] };

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer | Answer[]>;
let sent: { method: string; path: string }[];

function answer(status: number, body?: unknown): Answer {
  return { status, body };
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
  router.push.mockClear();
  params = { workspaceId: "w-1", taskId: "k-1", setId: "s-1" };
  answers = {
    [`GET ${LIST}?standing=waiting&limit=50&offset=0`]: answer(200, { tasks: [], total: 0, counts: COUNTS, data_counts: DATA_COUNTS }),
    [`GET ${LIST}?limit=50&offset=0`]: answer(200, { tasks: [SUMMARY, STALE_SUMMARY, UNCHECKED], total: 3, counts: COUNTS, data_counts: DATA_COUNTS }),
    [`GET ${LIST}?data=stale&limit=50&offset=0`]: answer(200, { tasks: [STALE_SUMMARY], total: 1, counts: COUNTS, data_counts: DATA_COUNTS }),
    "GET /api/workspaces/w-1/connections": answer(200, { connections: [{ id: "c-1", name: "Warehouse" }] }),
    [`GET ${CHECKS}`]: answer(200, CAN_CHECK),
    [`GET ${ONE}`]: answer(200, TASK),
    [`GET ${ONE}/revisions`]: answer(200, { current: 1, revisions: [{ number: 1 }], history: [] }),
    [`GET ${ONE}/edits`]: answer(200, { edits: [] }),
    "GET /api/workspaces/w-1/task-sets": answer(200, { sets: [] }),
  };
  as("editor");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    if (method !== "GET") sent.push({ method, path });
    const held = answers[`${method} ${path}`];
    // A list of answers is given one at a time, the last of them from then on.
    const found = Array.isArray(held) ? (held.length > 1 ? held.shift() : held[0]) : held;
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(JSON.stringify(found.body), { status: found.status });
  });
});

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

describe("how tasks' data stands, in the list", () => {
  it("says there are stale tasks, shows each task's standing with when, and narrows to the stale ones", async () => {
    open(<Tasks />);
    const note = await screen.findByRole("note");
    expect(note).toHaveTextContent("1 task is stale: the reference SQL no longer returns the result it was validated with.");
    await userEvent.click(within(note).getByRole("button", { name: "Show it" }));
    const row = (await screen.findByRole("link", { name: "Regions" })).closest("tr")!;
    expect(row).toHaveTextContent("Stale");
    expect(row).toHaveTextContent(/checked (just now|.* ago)/);
    expect(screen.getByLabelText("Its data")).toHaveValue("stale");
    expect(screen.getByRole("option", { name: "Stale (1)" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Still answers (1)" })).toBeInTheDocument();
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("says when the connection's tasks were last checked and what was found, and checks them again", async () => {
    answers[`POST ${CHECKS}`] = answer(202, { ...CHECK, id: "d-2", status: "queued", tasks: null, answers: 0, stale: 0, not_checked: 0 });
    open(<Tasks />);
    const panel = await screen.findByRole("region", { name: "Do the tasks still answer?" });
    expect(panel).toHaveTextContent("Checked 3 tasks: 1 still answers, 1 is stale, 1 could not be checked.");
    expect(panel).toHaveTextContent("asked for by Ada");
    expect(panel).not.toHaveTextContent("It was of one task");
    expect(panel).toHaveTextContent("it does not show that a task is still a good one");
    answers[`GET ${CHECKS}`] = [
      answer(200, { ...CAN_CHECK, can_start: false, code: "already_checking", checks: [{ ...CHECK, id: "d-2", status: "running", tasks: 3, answers: 1, stale: 0, not_checked: 0 }] }),
      answer(200, { ...CAN_CHECK, checks: [{ ...CHECK, id: "d-2", answers: 3, stale: 0, not_checked: 0 }] }),
    ];
    await userEvent.click(within(panel).getByRole("button", { name: "Check again" }));
    expect(sent).toEqual([{ method: "POST", path: CHECKS }]);
    expect(await within(panel).findByText("Checking: 1 of 3 tasks looked at.")).toBeInTheDocument();
    expect(await within(panel).findByText("Checked 3 tasks: 3 still answer, 0 are stale.", {}, { timeout: 5000 })).toBeInTheDocument();
  }, 15000);

  it("gives a viewer what was found and no way to check, and says why a check cannot start", async () => {
    as("viewer");
    const first = open(<Tasks />);
    const panel = await screen.findByRole("region", { name: "Do the tasks still answer?" });
    expect(within(panel).queryByRole("button")).toBeNull();
    first.unmount();
    as("editor");
    answers[`GET ${CHECKS}`] = answer(200, { checks: [], can_start: false, code: "nothing_to_check", reason: "This connection has no task to check yet.", tasks: 0 });
    open(<Tasks />);
    const empty = await screen.findByRole("region", { name: "Do the tasks still answer?" });
    expect(empty).toHaveTextContent("No check has been made of this connection's tasks.");
    expect(within(empty).getByRole("button", { name: "Check again" })).toBeDisabled();
    expect(empty).toHaveTextContent("This connection has no task to check yet.");
  });
});

describe("a task's data, on its page", () => {
  it("says it still answered and when, which is not to call it correct, and checks it again", async () => {
    answers[`POST ${ONE}/data-check`] = answer(202, { ...CHECK, id: "d-3", status: "queued", task_id: "k-1", tasks: null });
    answers[`GET ${CHECKS}/d-3`] = [answer(200, { ...CHECK, id: "d-3", status: "running", task_id: "k-1" }), answer(200, { ...CHECK, id: "d-3", task_id: "k-1" })];
    open(<TaskPage />);
    const data = await screen.findByRole("region", { name: "Its data" });
    expect(data).toHaveTextContent("Still answers");
    expect(data).toHaveTextContent(/Still answered when checked (just now|.* ago)\./);
    expect(data).toHaveTextContent("it does not show that the task is still a good one");
    expect(data).not.toHaveTextContent(/correct|up to date/i);
    expect(within(data).queryByRole("button", { name: "Re-validate" })).toBeNull();
    answers[`GET ${ONE}`] = answer(200, STALE_TASK);
    await userEvent.click(within(data).getByRole("button", { name: "Check again" }));
    expect(sent).toEqual([{ method: "POST", path: `${ONE}/data-check` }]);
    // When the check has ended the task is read again, and now says what the check found.
    expect(await within(data).findByText("This task is stale.", {}, { timeout: 6000 })).toBeInTheDocument();
  }, 15000);

  it("says why a task is stale and which table changed, keeps its earlier checks, and re-validates it", async () => {
    answers[`GET ${ONE}`] = answer(200, STALE_TASK);
    answers[`POST ${ONE}/revalidation`] = answer(202, { id: "e-9", kind: "revalidation", status: "queued" });
    open(<TaskPage />);
    const data = await screen.findByRole("region", { name: "Its data" });
    expect(data).toHaveTextContent("Stale");
    expect(data).toHaveTextContent(STALE);
    expect(data).toHaveTextContent("A table it reads had changed since it was validated: orders (its row count changed).");
    expect(data).toHaveTextContent("Still answers");
    expect(data).toHaveTextContent("after the graph was built");
    const stale = within(data).getByRole("note");
    expect(stale).toHaveTextContent("no solver can be judged on it, and a set holding it does not freeze");
    expect(stale).toHaveTextContent("puts the same title, question and SQL through all nine checks");
    expect(stale).toHaveTextContent("It asks the solver's model");
    await userEvent.click(within(stale).getByRole("button", { name: "Re-validate" }));
    expect(sent).toEqual([{ method: "POST", path: `${ONE}/revalidation` }]);
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/tasks/k-1/edit"));
  });

  it("shows why a re-validation was refused, and gives a viewer no way to check or re-validate", async () => {
    answers[`GET ${ONE}`] = answer(200, STALE_TASK);
    answers[`POST ${ONE}/revalidation`] = refusal(409, "decisions_waiting", "2 decisions are not in the graph yet. Build the graph again.");
    const first = open(<TaskPage />);
    const data = await screen.findByRole("region", { name: "Its data" });
    await userEvent.click(within(data).getByRole("button", { name: "Re-validate" }));
    expect(await within(data).findByRole("alert")).toHaveTextContent("2 decisions are not in the graph yet.");
    expect(router.push).not.toHaveBeenCalled();
    first.unmount();
    as("viewer");
    open(<TaskPage />);
    const read = await screen.findByRole("region", { name: "Its data" });
    expect(within(read).queryByRole("button")).toBeNull();
    expect(read).toHaveTextContent("An editor or an owner of this workspace can re-validate it.");
  });

  it("says a check that learned nothing beside what is known, and never calls the task stale for it", async () => {
    const unreached = { standing: "not_checked", reason: "It could not be checked: the database did not answer.", changed: [], checked_at: "2026-12-09T10:00:00Z", origin: "person" };
    answers[`GET ${ONE}`] = answer(200, { ...TASK, data_checks: [unreached, ANSWERED] });
    open(<TaskPage />);
    const data = await screen.findByRole("region", { name: "Its data" });
    expect(data).toHaveTextContent("Still answers");
    expect(data).toHaveTextContent("learned nothing: It could not be checked: the database did not answer.");
    expect(data).toHaveTextContent("What is said above is from the check before it.");
    expect(within(data).queryByText("This task is stale.")).toBeNull();
  });

  it("says a re-validated revision was re-validated, not edited by a person", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...TASK, revision: 2, revisions: 2, edited: true, origin: "revalidated", data: "not_checked", data_checked_at: null, data_check: null, data_checks: [] });
    open(<TaskPage />);
    expect(await screen.findByText("This revision was re-validated.")).toBeInTheDocument();
    expect(screen.queryByText("This revision was edited by a person.")).toBeNull();
    expect(screen.getByRole("region", { name: "Its data" })).toHaveTextContent("No check has been made of this revision.");
  });
});

describe("a re-validation being followed", () => {
  it("is called a re-validation, and says nothing a person wrote was changed", async () => {
    const edit = { id: "e-9", kind: "revalidation", from_revision: 1, title: "Orders by store", question: "Which stores?", sql: "SELECT 1", status: "checking", outcome: null, failed_check: "", reason: "", checks: [], solver_runs: [], revision: null, requested_by: "Ada", requested_at: "2026-12-09T10:00:00Z", claimed_at: "2026-12-09T10:00:01Z", finished_at: null };
    const form = { revision: 1, title: "Orders by store", question: "Which stores?", sql: "SELECT 1", package_problem: "", can_submit: false, code: "already_editing", reason: "An edit of this task is waiting or being checked.", under_way: edit, models: [], checks: ["sql_is_one_read_only_query", "solvers_agree"], max_title: 200, max_question: 4000, max_sql: 20000 };
    // Under way when the page opens; decided at the next look, when the form no longer names it.
    answers[`GET ${ONE}/edit-form`] = [answer(200, form), answer(200, { ...form, can_submit: true, code: "", reason: "", under_way: null })];
    answers[`GET ${ONE}/edits/e-9`] = [answer(200, edit), answer(200, { ...edit, status: "refused", outcome: "unsolved", failed_check: "solvers_agree", reason: "Only 1 of 3 solver runs returned the reference result.", checks: [{ name: "solvers_agree", passed: false, detail: "Only 1 of 3 solver runs returned the reference result." }], cost: { currency: "USD", requests: 3, sent: 900, received: 90, cost: "0.000189", unpriced: 0, unreported: 0, complete: true, lines: [], for_each_accepted_task: null } })];
    open(<EditTaskPage />);
    const followed = await screen.findByRole("region", { name: "This re-validation" });
    expect(followed).toHaveTextContent("Nothing a person wrote was changed.");
    expect(followed).toHaveTextContent("Being checked");
    // Its result stays on the page once it is decided, though the form has stopped naming it.
    expect(await within(followed).findByText("Refused by the checks", {}, { timeout: 5000 })).toBeInTheDocument();
    expect(followed).toHaveTextContent("Refused by “Solvers agree”");
    expect(followed).toHaveTextContent("The task is as it was");
    expect(followed).toHaveTextContent("What this check cost: 0.000189 USD, for 3 requests to a model.");
  }, 15000);
});

describe("a set that holds stale or unchecked tasks", () => {
  const ITEMS = [SUMMARY, STALE_SUMMARY, UNCHECKED];
  const HELD = {
    id: "s-1",
    connection_id: "c-1",
    connection_name: "Warehouse",
    name: "Baseline",
    note: "",
    tasks: 3,
    created_at: "2026-12-08T10:00:00Z",
    changed_at: "2026-12-08T12:00:00Z",
    latest_version: null,
    items: ITEMS,
    blockers: [{ code: "stale", message: "1 task is stale: its reference SQL no longer returns the result it was validated with. Re-validate it, or take it out.", task_ids: ["k-2"] }],
    notes: [{ code: "not_checked_lately", message: "1 task has not been checked since the graph was last built. Its data may have changed; check it now to find out.", task_ids: ["k-3"] }],
    max_tasks: 500,
    versions: [],
  };

  it("says a stale task stops it freezing, names what was not checked without refusing for it, and checks them", async () => {
    answers[`GET ${SET}`] = answer(200, HELD);
    answers[`GET ${SET}/check`] = answer(200, { graph_built_at: "2026-12-08T09:00:00Z", tasks: ITEMS.map((t) => ({ task_id: t.id, readable: true, problem: "", data_state: "unchanged", detail: "" })) });
    answers[`POST ${CHECKS}`] = answer(202, { ...CHECK, id: "d-4", status: "queued" });
    open(<TaskSetPage />);
    const row = (await screen.findByRole("link", { name: "Regions" })).closest("tr")!;
    expect(row).toHaveTextContent("Stale");
    expect(screen.getByText(/1 task is stale: its reference SQL no longer returns/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Freeze as version 1" })).toBeDisabled();
    const before = screen.getByText("Before you freeze.").closest("div")!;
    expect(before).toHaveTextContent("1 task has not been checked since the graph was last built.");
    expect(before).toHaveTextContent("Freezing is not refused for it: a check is only ever true as of when it ran.");
    await userEvent.click(await screen.findByRole("button", { name: "Check them now" }));
    expect(sent).toEqual([{ method: "POST", path: CHECKS }]);
  });
});

describe("what the screens say about a task's data", () => {
  it("names each standing, and says when with it", () => {
    expect(dataLabel("answers")).toBe("Still answers");
    expect(dataLabel("stale")).toBe("Stale");
    expect(dataLabel("not_checked")).toBe("Not checked");
    expect(dataWhen({ data: "not_checked", data_checked_at: null })).toBe("No check has been made of this revision.");
    expect(dataWhen({ data: "stale", data_checked_at: new Date().toISOString() })).toMatch(/^Found stale when checked /);
  });

  it("says what a check found, is doing, or why it stopped", () => {
    expect(checkSays({ ...CHECK, status: "queued" })).toBe("Waiting for the builder, which may be building a graph.");
    expect(checkSays({ ...CHECK, status: "running", tasks: null })).toBe("Checking.");
    expect(checkSays({ ...CHECK, answers: 2, stale: 0, not_checked: 0 })).toBe("Checked 2 tasks: 2 still answer, 0 are stale.");
    expect(checkSays({ ...CHECK, status: "failed", stopped: "The database could not be reached, so no task was checked.", answers: 0, stale: 0, not_checked: 0 })).toBe(
      "The database could not be reached, so no task was checked.",
    );
    expect(checkSays({ ...CHECK, status: "failed", stopped: "The check was stopped.", answers: 1, stale: 0, not_checked: 2 })).toBe(
      "The check did not finish. The check was stopped. Before that: 1 still answers, 0 are stale, 2 could not be checked.",
    );
    expect(checkAskedBy({ origin: "build", requested_by: null })).toBe("after the graph was built");
    expect(checkAskedBy({ origin: "person", requested_by: null })).toBe("asked for by someone since removed");
  });

  it("says a re-validated revision in words", () => {
    expect(originLabel({ origin: "revalidated", made_by: "Ada" })).toBe("Re-validated, asked for by Ada");
    expect(whyLabel("revalidated")).toBe("Re-validated");
  });
});
