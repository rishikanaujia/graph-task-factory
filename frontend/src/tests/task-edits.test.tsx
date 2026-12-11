// Editing a task, its revisions, comparing two and restoring one, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import EditTaskPage from "@/app/w/[workspaceId]/tasks/[taskId]/edit/page";
import TaskPage from "@/app/w/[workspaceId]/tasks/[taskId]/page";
import ComparePage from "@/app/w/[workspaceId]/tasks/[taskId]/revisions/[number]/compare/[other]/page";
import RevisionPage from "@/app/w/[workspaceId]/tasks/[taskId]/revisions/[number]/page";
import { SessionProvider } from "@/components/session";
import { editSays, editStatusLabel, originLabel, refusedBefore, shapeAndDifficulty } from "@/lib/edits";

const router = { replace: vi.fn(), push: vi.fn() };
let params: Record<string, string> = {};

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => params,
  useSelectedLayoutSegment: () => "tasks",
}));

const ONE = "/api/workspaces/w-1/tasks/k-1";
const CHECKS = [
  "sql_is_one_read_only_query",
  "question_has_no_solution",
  "sql_uses_only_the_scope",
  "sql_follows_the_outline",
  "joins_are_sound",
  "result_is_meaningful",
  "result_is_stable",
  "every_clause_matters",
  "solvers_agree",
];
const SQL = "SELECT s.name\nFROM stores s\nWHERE s.region = 'North'";
const FORM = {
  revision: 1,
  title: "Orders by store",
  question: "Which stores took web orders?",
  sql: "SELECT s.name FROM stores s",
  package_problem: "",
  can_submit: true,
  code: "",
  reason: "",
  under_way: null,
  models: [{ role: "solver", provider: "ollama", model: "small", local: true }],
  checks: CHECKS,
  max_title: 200,
  max_question: 4000,
  max_sql: 20000,
};
const EDIT = {
  id: "e-1",
  kind: "edit",
  from_revision: 1,
  title: "Stores in the <b>north</b>",
  question: "Which stores are in the north?",
  sql: SQL,
  status: "queued",
  outcome: null,
  failed_check: "",
  reason: "",
  checks: [],
  solver_runs: [],
  revision: null,
  requested_by: "Ada",
  requested_at: "2026-12-09T10:00:00Z",
  claimed_at: null,
  finished_at: null,
};
const passed = (names: string[]) => names.map((name) => ({ name, passed: true, detail: `${name} said yes.` }));
const REFUSED = {
  ...EDIT,
  status: "refused",
  outcome: "ambiguous",
  failed_check: "solvers_agree",
  reason: "3 of 3 solver runs agreed on a result that is not the reference's.",
  checks: [...passed(CHECKS.slice(0, 8)), { name: "solvers_agree", passed: false, detail: "3 of 3 solver runs agreed on a result that is not the reference's." }],
  solver_runs: [{ run: 1, provider: "ollama", model: "small", sql: "SELECT '<img src=x>'", outcome: "a different result" }],
};
const PASSED = { ...EDIT, status: "passed", outcome: "accepted", checks: passed(CHECKS), revision: 2 };
const FIRST = {
  number: 1,
  current: false,
  title: "Orders by store",
  shape: "join",
  difficulty: "medium",
  tables: ["orders", "stores"],
  origin: "generated",
  made_by: null,
  created_at: "2026-12-08T10:00:00Z",
  left_outline: false,
  refused_before: 0,
  refused_by_solvers: 0,
  standing: "approved",
  result_fingerprint: "r1",
};
const SECOND = {
  ...FIRST,
  number: 2,
  current: true,
  title: "Stores in the <b>north</b>",
  shape: "not measured",
  difficulty: "not measured",
  tables: ["stores"],
  origin: "edited",
  made_by: "Ada",
  created_at: "2026-12-09T10:01:00Z",
  left_outline: true,
  refused_before: 3,
  refused_by_solvers: 2,
  standing: "waiting",
  result_fingerprint: "r2",
};
const REVISIONS = {
  current: 2,
  revisions: [SECOND, FIRST],
  history: [
    { revision: 2, was: 1, why: "edited", by: "Ada", at: "2026-12-09T10:01:00Z" },
    { revision: 1, was: null, why: "generated", by: null, at: "2026-12-08T10:00:00Z" },
  ],
};
const PACKAGE = {
  title: "Orders by store",
  question: "Which stores took web orders?",
  sql: "SELECT s.name FROM stores s",
  dialect: "postgresql",
  shape: "join",
  snapshot: "s-1",
  facets: { difficulty: "medium" },
  columns: ["name"],
  rows: [["High Street"], ["<b>Dubai</b> Mall"]],
  total_rows: 2,
  result_fingerprint: "r1",
  tables: [{ name: "orders" }, { name: "stores" }],
  checks: [{ name: "sql_runs", passed: true, detail: "It ran." }],
  solver_runs: [],
  advisory: [],
  attempts: [],
  provenance: {},
  outline: null,
};
const REVIEW = { number: 1, revision: 1, decision: "approved", reason: "", note: "", reviewed_by: "Grace", reviewed_at: "2026-12-08T11:00:00Z" };
const FULL_FIRST = { ...FIRST, snapshot: "s-1", package: PACKAGE, package_problem: "", reviews: [REVIEW] };
const FULL_SECOND = {
  ...SECOND,
  snapshot: "s-2",
  package: { ...PACKAGE, title: SECOND.title, question: "Which stores are in the north?", sql: SQL, rows: [["Northgate"]], total_rows: 1, tables: [{ name: "stores" }] },
  package_problem: "",
  reviews: [],
};
const COMPARE = {
  a: FULL_FIRST,
  b: FULL_SECOND,
  title_changed: true,
  question_changed: true,
  sql_changed: true,
  tables_changed: true,
  outline_changed: false,
  same_result: false,
  sql_lines: [
    { side: "a", text: "SELECT s.name FROM stores s" },
    { side: "b", text: "SELECT s.name" },
    { side: "b", text: "FROM stores s" },
    { side: "b", text: "WHERE s.region = 'North'" },
  ],
};
const TASK = {
  id: "k-1",
  connection_id: "c-1",
  connection_name: "Warehouse",
  run_id: "r-1",
  title: SECOND.title,
  shape: "not measured",
  difficulty: "not measured",
  tables: ["stores"],
  revision: 2,
  standing: "waiting",
  created_at: "2026-12-08T10:00:00Z",
  reviewed_at: null,
  reviewed_by: null,
  data: "not_checked",
  data_checked_at: null,
  data_check: null,
  data_checks: [],
  result_fingerprint: "r2",
  snapshot: "s-2",
  package: FULL_SECOND.package,
  package_problem: "",
  graph: null,
  graph_problem: "",
  reviews: [],
  rejection_reasons: ["sql_wrong", "other"],
  sets: [],
  revisions: 2,
  edited: true,
  origin: "edited",
  left_outline: true,
  refused_before: 3,
  refused_by_solvers: 2,
};

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer | Answer[]>;
let sent: { method: string; path: string; body?: Record<string, unknown> }[];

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
  params = { workspaceId: "w-1", taskId: "k-1", number: "1", other: "2" };
  answers = {
    [`GET ${ONE}`]: answer(200, TASK),
    [`GET ${ONE}/edit-form`]: answer(200, FORM),
    [`GET ${ONE}/edits`]: answer(200, { edits: [] }),
    [`GET ${ONE}/revisions`]: answer(200, REVISIONS),
    [`GET ${ONE}/revisions/1`]: answer(200, FULL_FIRST),
    [`GET ${ONE}/revisions/1/compare/2`]: answer(200, COMPARE),
    "GET /api/workspaces/w-1/task-sets": answer(200, { sets: [] }),
  };
  as("editor");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    if (method !== "GET") sent.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const held = answers[`${method} ${path}`];
    // A list of answers is given one at a time, the last of them from then on: something that changes as it is followed.
    const found = Array.isArray(held) ? (held.length > 1 ? held.shift() : held[0]) : held;
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(JSON.stringify(found.body), { status: found.status });
  });
});

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

describe("editing a task", () => {
  it("starts from the task as it stands, says what the checks will do, and sends nothing until something is changed", async () => {
    open(<EditTaskPage />);
    expect(await screen.findByLabelText("Title")).toHaveValue("Orders by store");
    expect(screen.getByLabelText("Question")).toHaveValue("Which stores took web orders?");
    expect(screen.getByLabelText("Reference SQL")).toHaveValue("SELECT s.name FROM stores s");
    expect(screen.getByText(/becomes revision 2 only if every one passes/)).toBeInTheDocument();
    expect(screen.getByText(/None can be skipped/)).toHaveTextContent("Every clause matters; Solvers agree.");
    expect(screen.getByText(/The last asks small \(ollama, on this installation\)/)).toHaveTextContent(
      "not proof that the SQL is right",
    );
    expect(screen.getByText(/shape and difficulty are shown as not measured/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Check this edit" })).toBeDisabled();
    expect(screen.getByText("Nothing is changed yet: this is the task as it stands.")).toBeInTheDocument();
  });

  it("submits the edit and follows it until every check has passed and the task has a new revision", async () => {
    answers[`POST ${ONE}/edits`] = answer(202, EDIT);
    answers[`GET ${ONE}/edits/e-1`] = [
      answer(200, EDIT),
      answer(200, { ...EDIT, status: "checking", checks: passed(CHECKS.slice(0, 3)) }),
      answer(200, PASSED),
    ];
    open(<EditTaskPage />);
    const user = userEvent.setup();
    await user.clear(await screen.findByLabelText("Title"));
    await user.type(screen.getByLabelText("Title"), EDIT.title);
    await user.clear(screen.getByLabelText("Question"));
    await user.type(screen.getByLabelText("Question"), EDIT.question);
    await user.clear(screen.getByLabelText("Reference SQL"));
    await user.type(screen.getByLabelText("Reference SQL"), SQL);
    await user.click(screen.getByRole("button", { name: "Check this edit" }));
    expect(sent).toEqual([
      { method: "POST", path: `${ONE}/edits`, body: { revision: 1, title: EDIT.title, question: EDIT.question, sql: SQL } },
    ]);
    const followed = await screen.findByRole("region", { name: "This edit" });
    expect(await within(followed).findByText("Passed the checks", {}, { timeout: 5000 })).toBeInTheDocument();
    expect(followed).toHaveTextContent("The task is now revision 2, and waits for review");
    expect(within(followed).getAllByText(/^Passed:/)).toHaveLength(9);
    expect(within(followed).getByRole("link", { name: "Read the task" })).toHaveAttribute("href", "/w/w-1/tasks/k-1");
  }, 15000);

  it("shows the check that refused an edit, keeps what was typed, and lets it be changed and checked again", async () => {
    answers[`POST ${ONE}/edits`] = answer(202, EDIT);
    answers[`GET ${ONE}/edits/e-1`] = answer(200, REFUSED);
    open(<EditTaskPage />);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Question"), " Really?");
    await user.click(screen.getByRole("button", { name: "Check this edit" }));
    const followed = await screen.findByRole("region", { name: "This edit" });
    expect(await within(followed).findByText("Refused by the checks")).toBeInTheDocument();
    expect(followed).toHaveTextContent("Refused by “Solvers agree”: 3 of 3 solver runs agreed on a result that is not the reference's.");
    expect(followed).toHaveTextContent("The task is as it was");
    expect(within(followed).getAllByText(/^Passed:/)).toHaveLength(8);
    expect(within(followed).getByText(/^Refused:/)).toHaveTextContent("Solvers agree");
    // What a solver's model wrote is text, never markup.
    expect(followed.querySelector("img")).toBeNull();
    expect(followed).toHaveTextContent("SELECT '<img src=x>'");
    expect(screen.getByLabelText("Question")).toHaveValue("Which stores took web orders? Really?");
    expect(screen.getByRole("button", { name: "Check this edit" })).toBeEnabled();
  });

  it("follows an edit that was already under way, with the fields closed, and withdraws it while it waits", async () => {
    answers[`GET ${ONE}/edit-form`] = answer(200, { ...FORM, can_submit: false, code: "already_editing", reason: "An edit of this task is waiting or being checked.", under_way: EDIT });
    answers[`GET ${ONE}/edits/e-1`] = answer(200, EDIT);
    answers[`POST ${ONE}/edits/e-1/withdraw`] = answer(200, { ...EDIT, status: "failed", outcome: "withdrawn" });
    open(<EditTaskPage />);
    const followed = await screen.findByRole("region", { name: "This edit" });
    expect(followed).toHaveTextContent("Waiting for the runner");
    expect(followed).toHaveTextContent("a run or an evaluation may be ahead of it");
    expect(screen.getByLabelText("Title")).toBeDisabled();
    expect(screen.getByLabelText("Title")).toHaveValue(EDIT.title);
    expect(screen.queryByText(/An edit cannot be checked now/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Withdraw this edit" }));
    expect(sent).toEqual([{ method: "POST", path: `${ONE}/edits/e-1/withdraw`, body: undefined }]);
  });

  it("says why an edit cannot be checked now, and what the API refused", async () => {
    answers[`GET ${ONE}/edit-form`] = answer(200, { ...FORM, can_submit: false, code: "decisions_waiting", reason: "2 decisions are not in the graph yet. Build the graph again." });
    const first = open(<EditTaskPage />);
    expect(await screen.findByText(/An edit cannot be checked now/)).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent("2 decisions are not in the graph yet");
    await userEvent.type(screen.getByLabelText("Title"), "!");
    expect(screen.getByRole("button", { name: "Check this edit" })).toBeDisabled();
    first.unmount();

    answers[`GET ${ONE}/edit-form`] = answer(200, FORM);
    answers[`POST ${ONE}/edits`] = refusal(409, "already_editing", "An edit of this task is waiting or being checked.");
    open(<EditTaskPage />);
    await userEvent.type(await screen.findByLabelText("Title"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Check this edit" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("An edit of this task is waiting or being checked.");
  });

  it("gives a viewer the task to read and nothing to send, and says so when the package cannot be read", async () => {
    as("viewer");
    const first = open(<EditTaskPage />);
    expect(await screen.findByLabelText("Title")).toBeDisabled();
    expect(screen.getByText("An editor or an owner of this workspace can edit a task.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Check this edit" })).toBeNull();
    first.unmount();
    as("editor");
    answers[`GET ${ONE}/edit-form`] = answer(200, { ...FORM, title: null, question: null, sql: null, package_problem: "The package is missing.", can_submit: false, code: "package_unreadable", reason: "This task's package cannot be read, so there is nothing to edit." });
    open(<EditTaskPage />);
    expect(await screen.findByText(/There is nothing to edit: The package is missing\./)).toBeInTheDocument();
    expect(screen.queryByLabelText("Title")).toBeNull();
  });
});

describe("a task that was edited", () => {
  it("says a person edited it, what was not measured, and how many edits were refused before it", async () => {
    answers[`GET ${ONE}/edits`] = answer(200, { edits: [PASSED, { ...REFUSED, id: "e-0", title: "An earlier try" }] });
    open(<TaskPage />);
    expect(await screen.findByText("This revision was edited by a person.")).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent("3 edits were refused before this one, 2 of them by solver agreement.");
    expect(screen.getByRole("note")).toHaveTextContent("its shape and difficulty were not measured");
    expect(screen.getByText(/Shape and difficulty not measured\. From/)).toHaveTextContent("Revision 2 of 2.");
    expect(screen.getByRole("link", { name: "Edit" })).toHaveAttribute("href", "/w/w-1/tasks/k-1/edit");
    // The title a person typed is text.
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Stores in the <b>north</b>");

    const table = (await screen.findByRole("columnheader", { name: "Revision" })).closest("table")!;
    const [, second, first] = within(table).getAllByRole("row");
    expect(second).toHaveTextContent("Revision 2the task as it stands");
    expect(second).toHaveTextContent("Edited by Ada");
    expect(second).toHaveTextContent("Shape and difficulty not measurededited beyond its outline");
    expect(second).toHaveTextContent("Waiting for review");
    expect(first).toHaveTextContent("Generated by a run");
    expect(first).toHaveTextContent("Join, medium");
    expect(first).toHaveTextContent("Approved");
    expect(within(first!).getByRole("link", { name: "Revision 1" })).toHaveAttribute("href", "/w/w-1/tasks/k-1/revisions/1");
    expect(within(first!).getByRole("link", { name: "With revision 2" })).toHaveAttribute(
      "href",
      "/w/w-1/tasks/k-1/revisions/1/compare/2",
    );
    expect(screen.getByText("Edited: revision 2")).toBeInTheDocument();

    // The edit that was refused is kept, with the check that refused it; the one that passed is a revision above.
    const refused = screen.getByRole("heading", { name: "Edits that did not become a revision" }).parentElement!;
    expect(within(refused).getByText("An earlier try")).toBeInTheDocument();
    expect(refused).toHaveTextContent("Refused by “Solvers agree”");
    expect(within(refused).queryByText("Passed the checks")).toBeNull();
  });

  it("offers a viewer no edit, and a task nobody edited says so", async () => {
    as("viewer");
    answers[`GET ${ONE}`] = answer(200, { ...TASK, revision: 1, revisions: 1, edited: false, left_outline: false, shape: "join", difficulty: "medium" });
    answers[`GET ${ONE}/revisions`] = answer(200, { current: 1, revisions: [{ ...FIRST, current: true }], history: [REVISIONS.history[1]] });
    open(<TaskPage />);
    expect(await screen.findByText(/This task is as a run generated it: revision 1/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Edit" })).toBeNull();
    expect(screen.queryByText("This revision was edited by a person.")).toBeNull();
    expect(screen.getByText(/Join, medium\. From/)).toHaveTextContent("Revision 1.");
  });
});

describe("an earlier revision", () => {
  it("says it is not the task as it stands, shows what it held, and restores it", async () => {
    answers[`POST ${ONE}/revisions/1/restore`] = answer(200, REVISIONS);
    open(<RevisionPage />);
    expect(await screen.findByRole("heading", { level: 1, name: "Revision 1: Orders by store" })).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent("This is not the task as it stands.");
    expect(screen.getByRole("region", { name: "How this revision stands in review" })).toHaveTextContent("Approvedby Grace");
    const restore = screen.getByRole("region", { name: "Make this the task again" });
    expect(restore).toHaveTextContent("Nothing is checked again and no revision is added");
    expect(restore).toHaveTextContent("Frozen versions and past evaluations are not touched");
    expect(screen.getByText("Which stores took web orders?")).toBeInTheDocument();
    // A value from the database is text.
    expect(screen.getByRole("cell", { name: "<b>Dubai</b> Mall" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Restore revision 1" }));
    expect(sent).toEqual([{ method: "POST", path: `${ONE}/revisions/1/restore`, body: undefined }]);
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/tasks/k-1"));
  });

  it("says why it cannot be restored, gives a viewer no button, and offers none for the current revision", async () => {
    answers[`POST ${ONE}/revisions/1/restore`] = refusal(409, "cannot_restore", "An edit of this task is waiting or being checked. Wait for it, or withdraw it.");
    const first = open(<RevisionPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Restore revision 1" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("An edit of this task is waiting or being checked.");
    expect(router.push).not.toHaveBeenCalled();
    first.unmount();

    as("viewer");
    const second = open(<RevisionPage />);
    expect(await screen.findByText("An editor or an owner of this workspace can restore it.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Restore/ })).toBeNull();
    second.unmount();

    answers[`GET ${ONE}/revisions/1`] = answer(200, { ...FULL_FIRST, current: true });
    open(<RevisionPage />);
    expect(await screen.findByText(/This revision is the task as it stands/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Make this the task again" })).toBeNull();
  });
});

describe("two revisions side by side", () => {
  it("says what differs, marks the lines of SQL only one has, and shows each result", async () => {
    open(<ComparePage />);
    expect(await screen.findByRole("heading", { level: 1, name: "Revision 1 beside revision 2" })).toBeInTheDocument();
    const differs = screen.getByRole("table", { name: "What differs" });
    expect(within(differs).getByRole("row", { name: /Title/ })).toHaveTextContent("Differs");
    expect(within(differs).getByRole("row", { name: /Outline/ })).toHaveTextContent("The same");
    expect(within(differs).getByRole("row", { name: /Expected result/ })).toHaveTextContent("Differs");
    const sql = screen.getByLabelText("The two reference SQLs, line by line");
    expect(sql.querySelectorAll(".diff-a")).toHaveLength(1);
    expect(sql.querySelectorAll(".diff-b")).toHaveLength(3);
    expect(sql.querySelector(".diff-a")).toHaveTextContent("− SELECT s.name FROM stores s");
    expect(screen.getByText(/Lines marked − are only in revision 1/)).toBeInTheDocument();
    const second = screen.getByRole("region", { name: "Revision 2, the task as it stands" });
    expect(second).toHaveTextContent("Edited by Ada");
    expect(second).toHaveTextContent("Shape and difficulty not measured");
    expect(second).toHaveTextContent("3 edits were refused before this one, 2 of them by solver agreement.");
    expect(second).toHaveTextContent("Stores in the <b>north</b>");
    expect(screen.getByRole("region", { name: "Revision 1: result and checks" })).toHaveTextContent("<b>Dubai</b> Mall");
    expect(screen.getByRole("region", { name: "Revision 2, the task as it stands: result and checks" })).toHaveTextContent("Northgate");
  });

  it("compares with the task as it stands when asked for the current revision, and shows what cannot be read", async () => {
    params = { ...params, other: "current" };
    answers[`GET ${ONE}/revisions/1/compare/2`] = answer(200, {
      ...COMPARE,
      b: { ...FULL_SECOND, package: null, package_problem: "The package is missing." },
      title_changed: null,
      question_changed: null,
      sql_changed: null,
      tables_changed: null,
      outline_changed: null,
      sql_lines: [],
    });
    open(<ComparePage />);
    const differs = await screen.findByRole("table", { name: "What differs" });
    expect(within(differs).getByRole("row", { name: /Reference SQL/ })).toHaveTextContent("Not known");
    expect(screen.getByText(/The two cannot be laid line by line/)).toBeInTheDocument();
    expect(screen.getAllByText(/Cannot be shown: The package is missing\./).length).toBeGreaterThan(0);
  });
});

describe("what the editing screens say", () => {
  it("names how an edit stands and why it did not become a revision", () => {
    expect(editStatusLabel({ status: "queued", outcome: null })).toBe("Waiting for the runner");
    expect(editStatusLabel({ status: "failed", outcome: "withdrawn" })).toBe("Withdrawn");
    expect(editStatusLabel({ status: "failed", outcome: "did_not_finish" })).toBe("Could not be checked");
    expect(editSays({ ...EDIT, status: "refused", outcome: "rejected by the checks", failed_check: "joins_are_sound", reason: "No." })).toBe(
      "Refused by “Joins are sound”: No.",
    );
    expect(editSays({ ...EDIT, status: "failed", outcome: "did_not_finish", reason: "The check did not finish." })).toBe("The check did not finish.");
    expect(editSays(PASSED)).toBe("");
  });

  it("counts refused edits in words, and says what was not measured", () => {
    expect(refusedBefore({ refused_before: 0, refused_by_solvers: 0 })).toBe("");
    expect(refusedBefore({ refused_before: 1, refused_by_solvers: 1 })).toBe("1 edit was refused before this one, by solver agreement.");
    expect(refusedBefore({ refused_before: 2, refused_by_solvers: 0 })).toBe("2 edits were refused before this one, none of them by solver agreement.");
    expect(shapeAndDifficulty({ shape: "filter", difficulty: "easy" })).toBe("Filter, easy");
    expect(shapeAndDifficulty({ shape: "not measured", difficulty: "not measured" })).toBe("Shape and difficulty not measured");
    expect(originLabel({ origin: "edited", made_by: null })).toBe("Edited by someone since removed");
  });
});
