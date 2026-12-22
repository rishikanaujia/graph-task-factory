// The task screens, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import TaskPage from "@/app/w/[workspaceId]/tasks/[taskId]/page";
import Tasks from "@/app/w/[workspaceId]/tasks/page";
import { SessionProvider } from "@/components/session";
import {
  cautions,
  cellText,
  filterKind,
  filterValues,
  reasonLabel,
  rowsShown,
  shareApproved,
  standingLabel,
} from "@/lib/tasks";

let params: Record<string, string> = {};

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useParams: () => params,
  useSelectedLayoutSegment: () => "tasks",
}));

const LIST = "/api/workspaces/w-1/tasks";
const ONE = `${LIST}/k-1`;
const SUMMARY = {
  id: "k-1",
  connection_id: "c-1",
  connection_name: "Warehouse",
  run_id: "r-1",
  title: "Orders by store",
  shape: "join",
  difficulty: "medium",
  tables: ["orders", "stores"],
  revision: 1,
  standing: "waiting",
  created_at: "2026-12-08T10:00:00Z",
  reviewed_at: null,
  reviewed_by: null,
  data: "not_checked",
  data_checked_at: null,
};
const JOIN = { from_table: "orders", from_column: "store_id", to_table: "stores", to_column: "store_id" };
const PACKAGE = {
  title: "Orders by store",
  question: "Which stores took web orders?",
  sql: "SELECT s.name, s.opened FROM orders o JOIN stores s ON o.store_id = s.store_id WHERE o.channel = 'Web'",
  dialect: "postgresql",
  shape: "join",
  snapshot: "s-1",
  facets: { joins: 1, value_ambiguity: 2, code_spelling: false, difficulty: "medium" },
  columns: ["name", "opened"],
  rows: [
    ["High Street", "2019-04-01"],
    ["<b>Dubai</b> Mall", null],
  ],
  total_rows: 2,
  result_fingerprint: "abc123",
  tables: [
    { name: "orders", rows: 100, checksum: "o-1", signature: "sig-o" },
    { name: "stores", rows: 12, checksum: null, signature: "sig-s" },
  ],
  checks: [
    { name: "sql_runs", passed: true, detail: "It ran." },
    { name: "solvers_agree", passed: true, detail: "3 of 3 solver runs returned the reference result." },
  ],
  solver_runs: [{ run: 1, provider: "ollama", model: "small", sql: "SELECT 1", outcome: "matches" }],
  advisory: [{ name: "reads_naturally", passed: true, detail: "It reads as a person would ask it." }],
  attempts: [
    { question: "Q?", sql: "SELECT x FROM nowhere", error: "", refused_by: "sql_runs", reason: "No such table." },
    { question: "Q?", sql: "SELECT 1", error: "", refused_by: "", reason: "" },
  ],
  provenance: { designer: "ollama small", author: "ollama small", solver: "ollama small" },
  outline: {
    root: "orders",
    tables: ["orders", "stores"],
    joins: [JOIN],
    filters: [
      { table: "orders", column: "channel", value: "Web", rows: 40, kind: "equals", others: [], lookup: "", means: "" },
      { table: "orders", column: "status", value: "OPEN", rows: 12, kind: "one_of", others: ["HELD"], lookup: "", means: "" },
      { table: "stores", column: "region", value: "North", rows: 9, kind: "not", others: [], lookup: "", means: "" },
    ],
    returns: { columns: [["stores", "name"]] as [string, string][], function: null, measure: null, limit: null },
  },
};
const GRAPH = {
  built_at: "2026-12-08T09:00:00Z",
  snapshot: "s-1",
  tables: [
    { name: "orders", state: "unchanged", detail: "Its checksum is the same." },
    { name: "stores", state: "unchanged", detail: "It has the same number of rows." },
  ],
  joins: [{ ...JOIN, in_graph: true, usable: true, decision: null, waiting: false }],
};
const TASK = {
  ...SUMMARY,
  result_fingerprint: "abc123",
  snapshot: "s-1",
  package: PACKAGE,
  package_problem: "",
  graph: GRAPH,
  graph_problem: "",
  reviews: [],
  rejection_reasons: ["sql_wrong", "question_unclear", "trivial", "reveals", "other"],
  sets: [],
  revisions: 1,
  edited: false,
  origin: "generated",
  left_outline: false,
  refused_before: 0,
  refused_by_solvers: 0,
  data_check: null,
  data_checks: [],
};
const COUNTS = { waiting: 1, approved: 3, rejected: 1 };
const DATA_COUNTS = { answers: 0, stale: 0, not_checked: 4 };
// No check has been made of the connection's tasks, and one may be.
const NO_CHECKS = { checks: [], can_start: true, code: "", reason: "", tasks: 1 };

type Answer = { status: number; body?: unknown; headers?: Record<string, string> };
let answers: Record<string, Answer>;
let sent: { method: string; path: string; body?: Record<string, unknown> }[];
let asked: string[];
let saved: string[];

function answer(status: number, body?: unknown, headers?: Record<string, string>): Answer {
  return { status, body, headers };
}

function as(role: string) {
  answers["GET /api/me"] = answer(200, {
    user: { id: "u-1", email: "ada@example.com", name: "Ada" },
    workspaces: [{ id: "w-1", name: "Analytics", role }],
  });
}

beforeEach(() => {
  sent = [];
  asked = [];
  saved = [];
  params = { workspaceId: "w-1", taskId: "k-1" };
  answers = {
    "GET /api/workspaces/w-1/task-sets": answer(200, { sets: [] }),
    [`GET ${ONE}`]: answer(200, TASK),
    // A task nobody has edited: one revision, no edits.
    [`GET ${ONE}/revisions`]: answer(200, { current: 1, revisions: [{ number: 1 }], history: [] }),
    [`GET ${ONE}/edits`]: answer(200, { edits: [] }),
    "GET /api/workspaces/w-1/connections/c-1/data-checks": answer(200, NO_CHECKS),
    "GET /api/workspaces/w-1/connections": answer(200, {
      connections: [
        { id: "c-1", name: "Warehouse" },
        { id: "c-2", name: "Ledger" },
      ],
    }),
  };
  as("editor");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    asked.push(`${method} ${path}`);
    if (method !== "GET") sent.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    const body = typeof found.body === "string" ? found.body : JSON.stringify(found.body);
    return new Response(body, { status: found.status, headers: found.headers });
  });
  // A browser keeps a downloaded file by following a link made for it; here the link's name is recorded.
  vi.stubGlobal("URL", { ...URL, createObjectURL: () => "blob:made", revokeObjectURL: () => undefined });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    saved.push(this.download);
  });
});

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

describe("what the task screens say", () => {
  it("says rejected in review in full, and a reason in words", () => {
    expect(standingLabel("rejected")).toBe("Rejected in review");
    expect(standingLabel("waiting")).toBe("Waiting for review");
    expect(reasonLabel("sql_wrong")).toBe("The SQL does not answer the question");
    expect(reasonLabel("something_new")).toBe("something_new");
  });

  it("says how a filter compares its column, reading a package from before kinds as equals", () => {
    expect(filterKind(undefined)).toBe("Equals");
    expect(filterKind("flag")).toBe("Flag");
    expect(filterKind("not")).toBe("Left out");
    expect(filterValues({ value: "A" })).toBe("A");
    expect(filterValues({ kind: "flag", value: "Y", others: ["N"] })).toBe("Y");
    expect(filterValues({ kind: "one_of", value: "Web", others: ["Phone", "Store"] })).toBe("Web, Phone, Store");
    expect(filterValues({ value: "CRK", lookup: "code", means: "Cork" })).toBe("CRK, meaning Cork");
    expect(filterValues({ value: "Cork", lookup: "meaning", means: "CRK" })).toBe("Cork, for the code CRK");
  });

  it("shows a missing value as such, and says how much of a result is on the page", () => {
    expect(cellText(null)).toEqual({ text: "null", none: true });
    expect(cellText(0)).toEqual({ text: "0", none: false });
    expect(cellText("")).toEqual({ text: "", none: false });
    expect(rowsShown(0, 0)).toBe("The reference SQL returned no rows.");
    expect(rowsShown(1, 1)).toBe("1 row.");
    expect(rowsShown(200, 1234)).toBe("The first 200 of 1,234 rows. The whole result is in the download.");
    expect(shareApproved({ approved: 3, rejected: 1 })).toBe("3 of 4 reviewed tasks approved");
    expect(shareApproved({ approved: 0, rejected: 0 })).toBe("");
  });

  it("warns of changed data and of a join since rejected, gone or no longer used, and of nothing otherwise", () => {
    expect(cautions(TASK)).toEqual([]);
    const changed = { ...GRAPH, tables: [GRAPH.tables[0]!, { name: "stores", state: "changed", detail: "It had 12 rows and has 13." }] };
    expect(cautions({ ...TASK, graph: changed })).toEqual([
      "The data may have changed since this task was validated: stores (it had 12 rows and has 13). Its expected result may no longer be what the SQL returns.",
    ]);
    const join = GRAPH.joins[0]!;
    const said = (now: object) => cautions({ ...TASK, graph: { ...GRAPH, joins: [{ ...join, ...now }] } })[0];
    expect(said({ decision: "rejected", waiting: true })).toMatch(/A person has since rejected the join orders.store_id = stores.store_id/);
    expect(said({ in_graph: false, usable: null })).toMatch(/is not in the graph now/);
    expect(said({ usable: false })).toMatch(/would not be used for tasks today/);
    expect(cautions({ ...TASK, package: null, package_problem: "Its result does not match." })).toEqual(["Its result does not match."]);
  });
});

describe("the tasks of a workspace", () => {
  it("shows those waiting first, with the count at each standing and the share approved", async () => {
    answers[`GET ${LIST}?standing=waiting&limit=50&offset=0`] = answer(200, { tasks: [SUMMARY], total: 1, counts: COUNTS, data_counts: DATA_COUNTS });
    open(<Tasks />);
    const row = (await screen.findByRole("link", { name: "Orders by store" })).closest("tr")!;
    expect(within(row).getByRole("link")).toHaveAttribute("href", "/w/w-1/tasks/k-1");
    expect(row).toHaveTextContent("Warehouse");
    expect(row).toHaveTextContent("orders, stores");
    expect(row).toHaveTextContent("Waiting for review");
    expect(screen.getByRole("button", { name: "Waiting for review (1)" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Approved (3)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rejected in review (1)" })).toBeInTheDocument();
    expect(screen.getByText("3 of 4 reviewed tasks approved.")).toBeInTheDocument();
    expect(screen.getByText("1 to 1 of 1")).toBeInTheDocument();
  });

  it("narrows by standing and connection, and offers a connection's approved tasks as a download", async () => {
    answers[`GET ${LIST}?standing=waiting&limit=50&offset=0`] = answer(200, { tasks: [], total: 0, counts: COUNTS, data_counts: DATA_COUNTS });
    const approved = { ...SUMMARY, standing: "approved", reviewed_at: "2026-12-08T11:00:00Z", reviewed_by: "Ada" };
    answers[`GET ${LIST}?standing=approved&limit=50&offset=0`] = answer(200, { tasks: [approved], total: 1, counts: COUNTS, data_counts: DATA_COUNTS });
    answers[`GET ${LIST}?standing=approved&connection=c-1&limit=50&offset=0`] = answer(200, { tasks: [approved], total: 1, counts: COUNTS, data_counts: DATA_COUNTS });
    answers["GET /api/workspaces/w-1/connections/c-1/tasks/download"] = answer(200, "PK", {
      "content-disposition": 'attachment; filename="approved-tasks-c1.zip"',
    });
    open(<Tasks />);
    expect(await screen.findByText("No task is waiting for review.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approved (3)" }));
    const row = (await screen.findByRole("link", { name: "Orders by store" })).closest("tr")!;
    expect(row).toHaveTextContent("by Ada");
    expect(screen.queryByRole("button", { name: "Download approved tasks" })).not.toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Connection"), "c-1");
    const button = await screen.findByRole("button", { name: "Download approved tasks" });
    expect(screen.getByText(/values from the database. The download is recorded/)).toBeInTheDocument();
    await userEvent.click(button);
    await waitFor(() => expect(saved).toEqual(["approved-tasks-c1.zip"]));
  });

  it("shows a refusal to download where it was asked for", async () => {
    const approved = { ...SUMMARY, standing: "approved" };
    answers[`GET ${LIST}?standing=waiting&limit=50&offset=0`] = answer(200, { tasks: [], total: 0, counts: COUNTS, data_counts: DATA_COUNTS });
    answers[`GET ${LIST}?standing=approved&limit=50&offset=0`] = answer(200, { tasks: [approved], total: 1, counts: COUNTS, data_counts: DATA_COUNTS });
    answers[`GET ${LIST}?standing=approved&connection=c-1&limit=50&offset=0`] = answer(200, { tasks: [approved], total: 1, counts: COUNTS, data_counts: DATA_COUNTS });
    answers["GET /api/workspaces/w-1/connections/c-1/tasks/download"] = answer(503, {
      error: { code: "tasks_unavailable", message: "Tasks cannot be read just now. Try again in a moment." },
    });
    open(<Tasks />);
    await userEvent.click(await screen.findByRole("button", { name: "Approved (3)" }));
    await userEvent.selectOptions(await screen.findByLabelText("Connection"), "c-1");
    await userEvent.click(await screen.findByRole("button", { name: "Download approved tasks" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Tasks cannot be read just now.");
    expect(saved).toEqual([]);
  });
});

describe("a task", () => {
  it("shows its question, SQL, result, the part of the graph it uses, its checks and where it came from", async () => {
    open(<TaskPage />);
    expect(await screen.findByRole("heading", { name: "Orders by store" })).toBeInTheDocument();
    expect(screen.getByText("Which stores took web orders?")).toBeInTheDocument();
    expect(screen.getByText(PACKAGE.sql)).toBeInTheDocument();
    expect(screen.getByText("2 rows.")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "opened" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "High Street" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "null" })).toHaveClass("muted");

    const tables = screen.getByRole("table", { name: "Tables it reads" });
    expect(within(tables).getByRole("link", { name: "orders" })).toHaveAttribute(
      "href",
      "/w/w-1/connections/c-1/graph/table?name=orders",
    );
    expect(within(tables).getByRole("rowheader", { name: /orders/ }).closest("tr")).toHaveTextContent("As it was");
    expect(screen.getByRole("table", { name: "Joins it follows" })).toHaveTextContent("orders.store_id = stores.store_id");
    expect(screen.getByRole("table", { name: "Joins it follows" })).toHaveTextContent("Used for tasks");
    const filters = screen.getByRole("table", { name: "Stored values it filters on" });
    expect(filters).toHaveTextContent("orders.channel");
    expect(filters).toHaveTextContent("Web");
    // How each value is compared: a list shows every value, a value left out says so (docs/product/R17.md).
    expect(within(filters).getByRole("rowheader", { name: "orders.channel" }).closest("tr")).toHaveTextContent("Equals");
    const list = within(filters).getByRole("rowheader", { name: "orders.status" }).closest("tr");
    expect(list).toHaveTextContent("One of");
    expect(list).toHaveTextContent("OPEN, HELD");
    expect(within(filters).getByRole("rowheader", { name: "stores.region" }).closest("tr")).toHaveTextContent("Left out");
    expect(screen.getByText("Value ambiguity").closest("div")).toHaveTextContent("2");
    expect(screen.getByText("Code spelling").closest("div")).toHaveTextContent("No");
    expect(screen.getByText(/Passed: SQL runs/)).toBeInTheDocument();
    expect(screen.getByText(/1 earlier attempts the checks refused/)).toBeInTheDocument();
    expect(screen.getByText("abc123")).toBeInTheDocument();
    expect(screen.getByText(/evidence that the question can be answered and read one way, not proof/)).toBeInTheDocument();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    expect(screen.queryByText(/correct/i)).not.toBeInTheDocument();
  });

  it("shows a value from the database as text", async () => {
    const { container } = open(<TaskPage />);
    expect(await screen.findByRole("cell", { name: "<b>Dubai</b> Mall" })).toBeInTheDocument();
    expect(container.querySelector("td b")).toBeNull();
  });

  it("puts what a reviewer should know above the buttons", async () => {
    const stale = { name: "stores", state: "changed", detail: "It had 12 rows and has 13." };
    const rejected = { ...GRAPH.joins[0]!, decision: "rejected", waiting: true };
    answers[`GET ${ONE}`] = answer(200, { ...TASK, graph: { ...GRAPH, tables: [GRAPH.tables[0], stale], joins: [rejected] } });
    open(<TaskPage />);
    const note = await screen.findByRole("note");
    expect(note).toHaveTextContent("Before you decide");
    expect(note).toHaveTextContent("stores (it had 12 rows and has 13)");
    expect(note).toHaveTextContent("A person has since rejected the join orders.store_id = stores.store_id");
    expect(note.compareDocumentPosition(screen.getByRole("button", { name: "Approve" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("table", { name: "Joins it follows" })).toHaveTextContent("Rejected by a person since; not in the graph yet");
    expect(screen.getByRole("button", { name: "Approve" })).toBeEnabled();
  });

  it("approves the revision on the page", async () => {
    const by = { number: 1, revision: 1, decision: "approved", reason: "", note: "", reviewed_by: "Ada", reviewed_at: "2026-12-08T11:00:00Z" };
    answers[`PUT ${ONE}/review`] = answer(200, { ...SUMMARY, standing: "approved", reviews: [by] });
    open(<TaskPage />);
    const approve = await screen.findByRole("button", { name: "Approve" });
    answers[`GET ${ONE}`] = answer(200, { ...TASK, standing: "approved", reviews: [by] });
    await userEvent.click(approve);
    await waitFor(() => expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled());
    expect(sent).toEqual([{ method: "PUT", path: `${ONE}/review`, body: { revision: 1, decision: "approved", reason: "", note: "" } }]);
    expect(screen.getByRole("heading", { name: "Review" }).closest("section")).toHaveTextContent("Approved");
    expect(screen.getByRole("heading", { name: "Review" }).closest("section")).toHaveTextContent("by Ada");
  });

  it("rejects with one of the reasons, and needs a note for another reason", async () => {
    answers[`PUT ${ONE}/review`] = answer(200, { ...SUMMARY, standing: "rejected", reviews: [] });
    open(<TaskPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const reject = screen.getByRole("button", { name: "Reject task" });
    expect(reject).toBeDisabled();
    expect(screen.getAllByRole("radio")).toHaveLength(5);
    await userEvent.click(screen.getByLabelText("Another reason"));
    expect(reject).toBeDisabled();
    await userEvent.type(screen.getByLabelText("What is the reason?"), "It names a customer.");
    expect(reject).toBeEnabled();
    await userEvent.click(screen.getByLabelText("The SQL does not answer the question"));
    expect(screen.getByLabelText("A note (optional)")).toHaveValue("It names a customer.");
    await userEvent.click(reject);
    await waitFor(() =>
      expect(sent).toEqual([
        { method: "PUT", path: `${ONE}/review`, body: { revision: 1, decision: "rejected", reason: "sql_wrong", note: "It names a customer." } },
      ]),
    );
    await waitFor(() => expect(screen.queryByRole("button", { name: "Reject task" })).not.toBeInTheDocument());
  });

  it("shows a rejection with its reason, every review when there are several, and a refusal from the server", async () => {
    const reviews = [
      { number: 2, revision: 1, decision: "rejected", reason: "other", note: "It names a customer.", reviewed_by: "Ada", reviewed_at: "2026-12-08T11:00:00Z" },
      { number: 1, revision: 1, decision: "approved", reason: "", note: "", reviewed_by: null, reviewed_at: "2026-12-08T10:30:00Z" },
    ];
    answers[`GET ${ONE}`] = answer(200, { ...TASK, standing: "rejected", reviews });
    answers[`PUT ${ONE}/review`] = answer(422, { error: { code: "invalid_review", message: "That is not the task as it stands: it is at revision 2." } });
    open(<TaskPage />);
    const review = (await screen.findByRole("heading", { name: "Review" })).closest("section")!;
    expect(review).toHaveTextContent("Rejected in review");
    expect(review).toHaveTextContent("Another reason: It names a customer.");
    const history = screen.getByRole("heading", { name: "Every review" }).nextElementSibling!;
    expect(history).toHaveTextContent("Someone since removed");
    expect(within(history as HTMLElement).getAllByRole("row")).toHaveLength(3);
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("it is at revision 2");
  });

  it("downloads the task's package, and says so when it cannot", async () => {
    answers[`GET ${ONE}/download`] = answer(200, "PK", { "content-disposition": 'attachment; filename="task-k1.zip"' });
    open(<TaskPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Download" }));
    await waitFor(() => expect(saved).toEqual(["task-k1.zip"]));
    answers[`GET ${ONE}/download`] = answer(409, { error: { code: "package_unreadable", message: "This task's package cannot be read: a file is missing." } });
    await userEvent.click(screen.getByRole("button", { name: "Download" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("a file is missing");
    expect(saved).toEqual(["task-k1.zip"]);
  });

  it("still shows a task whose package cannot be read, and says why", async () => {
    answers[`GET ${ONE}`] = answer(200, {
      ...TASK,
      package: null,
      package_problem: "This task's package cannot be read: its result does not match its recorded hash.",
      graph: null,
      graph_problem: "The task's package could not be read, so there is nothing to compare.",
    });
    open(<TaskPage />);
    expect(await screen.findByRole("heading", { name: "Orders by store" })).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent("its result does not match its recorded hash");
    expect(screen.getByText(/question, SQL and result cannot be shown/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download" })).toBeDisabled();
    expect(screen.queryByRole("heading", { name: "Reference SQL" })).not.toBeInTheDocument();
  });

  it("gives a viewer everything to read, the download, and no review buttons; and not found for no such task", async () => {
    as("viewer");
    const first = open(<TaskPage />);
    expect(await screen.findByText("An editor or an owner of this workspace can review it.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download" })).toBeEnabled();
    first.unmount();

    answers[`GET ${ONE}`] = answer(404, { error: { code: "not_found", message: "Not found." } });
    open(<TaskPage />);
    expect(await screen.findByRole("heading", { name: "Not found" })).toBeInTheDocument();
  });
});
