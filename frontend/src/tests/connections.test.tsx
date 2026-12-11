// The connection screens, with the API replaced by fixed answers.

import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import EditConnection from "@/app/w/[workspaceId]/connections/[connectionId]/edit/page";
import ConnectionPage from "@/app/w/[workspaceId]/connections/[connectionId]/page";
import ScopePage from "@/app/w/[workspaceId]/connections/[connectionId]/scope/page";
import NewConnection from "@/app/w/[workspaceId]/connections/new/page";
import Connections from "@/app/w/[workspaceId]/connections/page";
import Home from "@/app/w/[workspaceId]/page";
import { SessionProvider } from "@/components/session";
import { ago, known, nextStep, progressLabel, rowsLabel, sizeLabel, tablesAndViews, testLabel } from "@/lib/connections";

const router = { replace: vi.fn(), push: vi.fn() };
let params: Record<string, string> = {};

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => params,
  useSelectedLayoutSegment: () => "connections",
}));

const ADA = { id: "u-1", email: "ada@example.com", name: "Ada Lovelace" };
const LIST = "/api/workspaces/w-1/connections";
const ONE = `${LIST}/c-1`;
const SECRET = "the-warehouse-password-91";

const PASSED = {
  id: "t-2",
  status: "succeeded",
  outcome: "ok",
  detail: "Connected. 9 tables and 1 view can be read.",
  requested_at: "2026-12-08T10:00:00Z",
  finished_at: "2026-12-08T10:00:01Z",
  tables: 9,
  views: 1,
  can_write: false,
  write_reason: "The account cannot create in schema sales or change any of its 10 tables and views",
  was_encrypted: true,
  server_version: "16.4",
  seconds: 0.21,
};
const BLANK = { tables: null, views: null, can_write: null, write_reason: "", was_encrypted: null, server_version: null, seconds: null };
const QUEUED = { ...BLANK, id: "t-3", status: "queued", outcome: null, detail: "", requested_at: "2026-12-08T10:05:00Z", finished_at: null };
const REFUSED = {
  ...BLANK,
  id: "t-1",
  status: "failed",
  outcome: "sign_in_refused",
  detail: 'PostgreSQL: password authentication failed for user "reader"',
  requested_at: "2026-12-08T09:00:00Z",
  finished_at: "2026-12-08T09:00:01Z",
};
const WAREHOUSE = {
  id: "c-1",
  name: "Warehouse",
  type: "postgresql",
  host: "db.example.com",
  port: 5432,
  database: "shop",
  schema_name: "sales",
  account: "reader",
  encrypted: true,
  created_at: "2026-12-08T09:00:00Z",
  changed_at: "2026-12-08T09:00:00Z",
  latest_test: PASSED,
  scope_tables: 0,
  graph: null,
  graph_is_of_scope: null,
  latest_build: null,
  decisions_waiting: 0,
};

const REPORT = {
  tables: 10,
  columns: 50,
  declared_joins: 9,
  values: 1710,
  indexed_columns: 22,
  roles: { category: 22, identifier: 15, measure: 5 },
  not_indexed: { "role is identifier": 15, "marked as personal data": 1 },
  personal_by_name: 1,
  personal_by_values: 0,
  personal_by_person: 0,
  joins_inferred: 4,
  joins_trusted: 3,
  joins_by_evidence: { name: 4 },
  columns_truncated: 0,
  tables_sampled: [],
  tables_without_checksum: 0,
  caps_reached: [],
  queries: 47,
  seconds: 0.5,
  disk_bytes: 86016,
};
const BUILD = {
  stage: "",
  done: 0,
  total: 0,
  scope_tables: 10,
  requested_at: "2026-12-08T10:10:00Z",
  started_at: null,
  finished_at: null,
  cancel_requested: false,
  outcome: null,
  detail: "",
  snapshot: null,
  report: null,
};
const BUILT = {
  ...BUILD,
  id: "b-1",
  status: "succeeded",
  started_at: "2026-12-08T10:10:01Z",
  finished_at: "2026-12-08T10:10:02Z",
  snapshot: "s-9044ad1",
  report: REPORT,
};
const WAITING = { ...BUILD, id: "b-2", status: "queued" };
const READING = { ...BUILD, id: "b-2", status: "running", stage: "reading tables", done: 41, total: 97 };
const BROKEN = {
  ...BUILD,
  id: "b-3",
  status: "failed",
  finished_at: "2026-12-08T10:20:00Z",
  outcome: "sign_in_refused",
  detail: "PostgreSQL: password authentication failed",
};
const WITH_GRAPH = { ...WAREHOUSE, scope_tables: 10, graph: BUILT, latest_build: BUILT, graph_is_of_scope: true };

const OFFERED = {
  read_at: "2026-12-08T10:00:01Z",
  truncated: false,
  tables: [
    { name: "customers", is_view: false, columns: 7, rows: 1200, rows_exact: false },
    { name: "order_lines", is_view: false, columns: 5, rows: 48213, rows_exact: true },
    { name: "orders", is_view: false, columns: 6, rows: 0, rows_exact: false },
    { name: "recent_orders", is_view: true, columns: 4, rows: null, rows_exact: false },
  ],
};
const NO_SCOPE = { tables: [], changed_at: null, missing: [] };

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer>;
let calls: { method: string; path: string; body?: Record<string, unknown> }[];

function answer(status: number, body?: unknown): Answer {
  return { status, body };
}

function failure(status: number, code: string, message: string): Answer {
  return answer(status, { error: { code, message } });
}

function as(role: string) {
  answers["GET /api/me"] = answer(200, { user: ADA, workspaces: [{ id: "w-1", name: "Analytics", role }] });
}

beforeEach(() => {
  router.replace.mockReset();
  router.push.mockReset();
  params = { workspaceId: "w-1", connectionId: "c-1" };
  calls = [];
  answers = {
    [`GET ${LIST}`]: answer(200, { connections: [WAREHOUSE] }),
    [`GET ${ONE}`]: answer(200, WAREHOUSE),
    [`GET ${ONE}/tests`]: answer(200, { tests: [PASSED, REFUSED] }),
    [`GET ${ONE}/builds`]: answer(200, { builds: [] }),
    [`GET ${ONE}/runs`]: answer(200, { runs: [] }),
    [`GET ${ONE}/catalogue`]: answer(200, OFFERED),
    [`GET ${ONE}/scope`]: answer(200, NO_SCOPE),
  };
  as("editor");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    calls.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(found.status === 204 ? null : JSON.stringify(found.body), { status: found.status });
  });
});

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

function sent(method: string, path: string) {
  return calls.filter((c) => c.method === method && c.path === path);
}

describe("the list of connections", () => {
  it("says there is none yet and offers an editor the way to add one", async () => {
    answers[`GET ${LIST}`] = answer(200, { connections: [] });
    open(<Connections />);
    expect(await screen.findByText(/No database is connected yet\./)).toHaveTextContent(
      "an account that can only read",
    );
    expect(screen.getByRole("link", { name: "Add connection" })).toHaveAttribute("href", "/w/w-1/connections/new");
  });

  it("lists each connection with where it goes and how its latest test ended", async () => {
    const writable = { ...WAREHOUSE, id: "c-2", name: "Archive", type: "mysql", latest_test: { ...PASSED, can_write: true } };
    const failing = { ...WAREHOUSE, id: "c-3", name: "Old", latest_test: REFUSED };
    const untested = { ...WAREHOUSE, id: "c-4", name: "New", latest_test: null };
    answers[`GET ${LIST}`] = answer(200, { connections: [writable, failing, untested, WAREHOUSE] });
    open(<Connections />);
    const rows = (await screen.findAllByRole("row")).slice(1);
    expect(rows.map((r) => within(r).getByRole("rowheader").textContent)).toEqual(["Archive", "Old", "New", "Warehouse"]);
    expect(within(rows[0]!).getByRole("link", { name: "Archive" })).toHaveAttribute("href", "/w/w-1/connections/c-2");
    expect(rows[0]).toHaveTextContent("MySQL");
    expect(rows[0]).toHaveTextContent("db.example.com:5432");
    expect(within(rows[0]!).getByText("Can write")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("Sign-in refused")).toBeInTheDocument();
    expect(within(rows[2]!).getByText("Not tested")).toBeInTheDocument();
    expect(within(rows[3]!).getByText("Connected")).toBeInTheDocument();
    expect(within(rows[3]!).queryByText("Can write")).not.toBeInTheDocument();
  });

  it("gives a viewer the list and no way to add", async () => {
    as("viewer");
    answers[`GET ${LIST}`] = answer(200, { connections: [] });
    open(<Connections />);
    expect(await screen.findByText(/An editor or an owner of this workspace can add one/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Add connection" })).not.toBeInTheDocument();
  });

  it("asks again while a test is under way, and stops once it has ended", async () => {
    answers[`GET ${LIST}`] = answer(200, { connections: [{ ...WAREHOUSE, latest_test: QUEUED }] });
    open(<Connections />);
    expect(await screen.findByText("Testing")).toBeInTheDocument();
    answers[`GET ${LIST}`] = answer(200, { connections: [WAREHOUSE] });
    expect(await screen.findByText("Connected", {}, { timeout: 3000 })).toBeInTheDocument();
    const asked = sent("GET", LIST).length;
    await new Promise((resolve) => setTimeout(resolve, 1300));
    expect(sent("GET", LIST).length).toBe(asked);
  });

  it("says so when the list cannot be read", async () => {
    answers[`GET ${LIST}`] = failure(500, "internal_error", "Something went wrong on our side.");
    open(<Connections />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong on our side.");
  });

  it("is counted on the workspace's home page", async () => {
    open(<Home />);
    expect(await screen.findByText(/One database is connected\./)).toBeInTheDocument();
  });
});

describe("adding a connection", () => {
  async function fill() {
    await userEvent.type(screen.getByLabelText("Name"), "Warehouse");
    await userEvent.type(screen.getByLabelText("Host"), "db.example.com");
    await userEvent.type(screen.getByLabelText("Database"), "shop");
    await userEvent.type(screen.getByLabelText("Account"), "reader");
    await userEvent.type(screen.getByLabelText(/^Password/), SECRET);
  }

  it("sends what was typed, encrypted unless turned off, and goes to the new connection", async () => {
    answers[`POST ${LIST}`] = answer(201, { ...WAREHOUSE, latest_test: QUEUED });
    open(<NewConnection />);
    await fill();
    await userEvent.type(screen.getByLabelText("Schema"), "sales");
    await userEvent.click(screen.getByRole("button", { name: "Add and test" }));

    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/connections/c-1"));
    expect(sent("POST", LIST)[0]!.body).toEqual({
      name: "Warehouse",
      type: "postgresql",
      host: "db.example.com",
      port: 5432,
      database: "shop",
      schema_name: "sales",
      account: "reader",
      password: SECRET,
      encrypted: true,
    });
  });

  it("follows the type with the usual port, and has a schema only for PostgreSQL", async () => {
    answers[`POST ${LIST}`] = answer(201, WAREHOUSE);
    open(<NewConnection />);
    expect(screen.getByLabelText("Port")).toHaveValue(5432);
    await userEvent.selectOptions(screen.getByLabelText("Type"), "MySQL");
    expect(screen.getByLabelText("Port")).toHaveValue(3306);
    expect(screen.queryByLabelText("Schema")).not.toBeInTheDocument();
    await fill();
    await userEvent.click(screen.getByLabelText("Encrypt the connection to the database"));
    await userEvent.click(screen.getByRole("button", { name: "Add and test" }));
    await waitFor(() => expect(sent("POST", LIST)).toHaveLength(1));
    expect(sent("POST", LIST)[0]!.body).toMatchObject({ type: "mysql", port: 3306, schema_name: "", encrypted: false });
  });

  it("shows the API's reason when the connection is refused, and keeps what was typed", async () => {
    answers[`POST ${LIST}`] = failure(
      422,
      "address_not_allowed",
      "db.example.com is on a private network or on this machine. The person who runs this installation can allow it by adding it to GTF_ALLOWED_DATABASE_HOSTS.",
    );
    open(<NewConnection />);
    await fill();
    await userEvent.click(screen.getByRole("button", { name: "Add and test" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("GTF_ALLOWED_DATABASE_HOSTS");
    expect(screen.getByLabelText("Host")).toHaveValue("db.example.com");
    expect(router.push).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Add and test" })).toBeEnabled();
  });

  it("keeps the password out of a browser's saved passwords and out of the page's text", async () => {
    open(<NewConnection />);
    const field = screen.getByLabelText(/^Password/);
    expect(field).toHaveAttribute("type", "password");
    expect(field).toHaveAttribute("autocomplete", "new-password");
    expect(field).toHaveValue("");
  });
});

describe("one connection", () => {
  it("shows where it goes, the latest test in words and the earlier ones, and never a password", async () => {
    const { container } = open(<ConnectionPage />);
    expect(await screen.findByRole("heading", { name: "Warehouse" })).toBeInTheDocument();
    expect(screen.getByText("db.example.com:5432")).toBeInTheDocument();
    expect(screen.getByText("Stored sealed. It is never shown.")).toBeInTheDocument();
    expect(screen.getByText("Connected. 9 tables and 1 view can be read.")).toBeInTheDocument();
    expect(screen.getByText("16.4")).toBeInTheDocument();
    expect(screen.getByText("0.2 s")).toBeInTheDocument();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    const earlier = screen.getByRole("table");
    expect(within(earlier).getAllByRole("row")).toHaveLength(2);
    expect(screen.getByText(/No graph has been built yet/)).toBeInTheDocument();
    expect(within(earlier).getByText("Sign-in refused")).toBeInTheDocument();
    expect(within(earlier).getByText(/password authentication failed/)).toBeInTheDocument();
    expect(container.querySelector('input[type="password"]')).toBeNull();
  });

  it("warns when the account can write, with the database's reason", async () => {
    const writable = { ...PASSED, can_write: true, write_reason: "The account is a superuser" };
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, latest_test: writable });
    open(<ConnectionPage />);
    const warning = await screen.findByRole("note");
    expect(warning).toHaveTextContent("This account can write to the database.");
    expect(warning).toHaveTextContent("The account is a superuser");
    expect(warning).toHaveTextContent("an account that can only read is the stronger guarantee");
  });

  it("shows a failed test with the reason, and what could not be told as not known", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, latest_test: REFUSED });
    answers[`GET ${ONE}/tests`] = answer(200, { tests: [REFUSED] });
    const first = open(<ConnectionPage />);
    // Once in the test's result, and once in the steps across the top.
    expect(await screen.findAllByText("Sign-in refused")).toHaveLength(2);
    expect(within(screen.getByRole("list", { name: "On the way to tasks" })).getByText("Sign-in refused")).toBeInTheDocument();
    expect(screen.getByText(/password authentication failed for user "reader"/)).toBeInTheDocument();
    expect(screen.queryByText("Server version")).not.toBeInTheDocument();
    first.unmount();

    const unsure = { ...PASSED, can_write: null, write_reason: "The account has roles, whose rights were not read" };
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, latest_test: unsure });
    open(<ConnectionPage />);
    expect(await screen.findByText("Not known. The account has roles, whose rights were not read")).toBeInTheDocument();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it("starts a test and shows it ending without being asked", async () => {
    answers[`POST ${ONE}/tests`] = answer(202, QUEUED);
    open(<ConnectionPage />);
    const button = await screen.findByRole("button", { name: "Test again" });
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, latest_test: QUEUED });
    await userEvent.click(button);
    expect(await screen.findByRole("button", { name: "Testing" })).toBeDisabled();
    expect(screen.getByText(/The connection is being tested/)).toBeInTheDocument();
    const done = { ...PASSED, id: "t-3", detail: "Connected. 12 tables and 0 views can be read." };
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, latest_test: done });
    expect(await screen.findByText(/12 tables and 0 views/, {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Test again" })).toBeEnabled();
    expect(sent("POST", `${ONE}/tests`)).toHaveLength(1);
  });

  it("shows the API's sentence when a test cannot be started", async () => {
    answers[`POST ${ONE}/tests`] = failure(503, "queue_unavailable", "The test could not be started: the job queue is not answering.");
    open(<ConnectionPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Test again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the job queue is not answering");
  });

  it("gives a viewer the page and nothing to press", async () => {
    as("viewer");
    open(<ConnectionPage />);
    expect(await screen.findByRole("heading", { name: "Warehouse" })).toBeInTheDocument();
    expect(screen.getByText("Connected. 9 tables and 1 view can be read.")).toBeInTheDocument();
    for (const name of ["Test again", "Delete"]) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Change" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Delete this connection" })).not.toBeInTheDocument();
  });

  it("says not found for a connection that is not there or is another workspace's", async () => {
    answers[`GET ${ONE}`] = failure(404, "not_found", "Not found.");
    answers[`GET ${ONE}/tests`] = failure(404, "not_found", "Not found.");
    open(<ConnectionPage />);
    expect(await screen.findByRole("heading", { name: "Not found" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "All connections" })).toHaveAttribute("href", "/w/w-1/connections");
  });

  it("shows text from the server as text", async () => {
    const markup = '<img src=x onerror="alert(1)">';
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, name: markup, host: markup, latest_test: { ...PASSED, detail: markup } });
    const { container } = open(<ConnectionPage />);
    expect(await screen.findByRole("heading", { name: markup })).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });
});

describe("a connection's next step", () => {
  it("is testing until a test passed, then choosing tables, then building, then a run", () => {
    expect(nextStep({ ...WAREHOUSE, latest_test: null })).toBe("test");
    expect(nextStep({ ...WAREHOUSE, latest_test: REFUSED })).toBe("test");
    expect(nextStep({ ...WAREHOUSE, latest_test: QUEUED })).toBe("test");
    expect(nextStep(WAREHOUSE)).toBe("scope");
    expect(nextStep({ ...WAREHOUSE, scope_tables: 3 })).toBe("build");
    expect(nextStep({ ...WAREHOUSE, scope_tables: 3, graph: {} as never })).toBe("run");
  });

  it("is the page's one primary action, with the steps before it shown as done", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, scope_tables: 3 });
    const { container } = open(<ConnectionPage />);
    const build = await screen.findByRole("link", { name: "Build the graph" });
    expect(build).toHaveClass("primary");
    expect(build).toHaveAttribute("href", "/w/w-1/connections/c-1/scope");
    expect(screen.getByRole("button", { name: "Test again" })).toHaveClass("secondary");
    expect(container.querySelectorAll(".heading .primary")).toHaveLength(1);
    const strip = screen.getByRole("list", { name: "On the way to tasks" });
    expect(within(strip).getAllByRole("listitem").map((step) => step.className)).toEqual([
      "strip-step done",
      "strip-step done",
      "strip-step current",
      "strip-step todo",
    ]);
  });
});

describe("deleting a connection", () => {
  it("is done only once its name has been typed, and then goes back to the list", async () => {
    answers[`DELETE ${ONE}`] = answer(204);
    open(<ConnectionPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    const confirm = screen.getByRole("button", { name: "Delete connection" });
    expect(confirm).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Type the connection's name/), "Warehous");
    expect(confirm).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Type the connection's name/), "e");
    await userEvent.click(confirm);
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/connections"));
    expect(sent("DELETE", ONE)).toHaveLength(1);
  });

  it("can be backed out of, and deletes nothing", async () => {
    open(<ConnectionPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await userEvent.type(screen.getByLabelText(/Type the connection's name/), "Warehouse");
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("button", { name: "Delete connection" })).not.toBeInTheDocument();
    expect(sent("DELETE", ONE)).toHaveLength(0);
  });
});

describe("changing a connection", () => {
  it("starts from what is stored, with the password empty and the type fixed", async () => {
    open(<EditConnection />);
    expect(await screen.findByLabelText("Name")).toHaveValue("Warehouse");
    expect(screen.getByLabelText("Host")).toHaveValue("db.example.com");
    expect(screen.getByLabelText(/^Password/)).toHaveValue("");
    expect(screen.getByLabelText(/^Password/)).not.toBeRequired();
    expect(screen.queryByLabelText("Type")).not.toBeInTheDocument();
    expect(screen.getByText(/A connection's type cannot be changed/)).toBeInTheDocument();
  });

  it("sends only what was changed, and no password unless one was typed", async () => {
    answers[`PATCH ${ONE}`] = answer(200, { ...WAREHOUSE, name: "Warehouse (EU)" });
    open(<EditConnection />);
    const name = await screen.findByLabelText("Name");
    await userEvent.clear(name);
    await userEvent.type(name, "Warehouse (EU)");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/connections/c-1"));
    expect(sent("PATCH", ONE)[0]!.body).toEqual({ name: "Warehouse (EU)" });
  });

  it("sends nothing when nothing was changed", async () => {
    open(<EditConnection />);
    await userEvent.click(await screen.findByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/connections/c-1"));
    expect(sent("PATCH", ONE)).toHaveLength(0);
  });

  it("shows the API asking for the password when the host changes without it, then sends both", async () => {
    answers[`PATCH ${ONE}`] = failure(
      422,
      "password_needed",
      "Changing the host, the port, the account or the encryption needs the connection's password entered again.",
    );
    open(<EditConnection />);
    const host = await screen.findByLabelText("Host");
    await userEvent.clear(host);
    await userEvent.type(host, "db2.example.com");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("needs the connection's password entered again");
    expect(router.push).not.toHaveBeenCalled();

    answers[`PATCH ${ONE}`] = answer(200, { ...WAREHOUSE, host: "db2.example.com", latest_test: QUEUED });
    await userEvent.type(screen.getByLabelText(/^Password/), SECRET);
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/connections/c-1"));
    expect(sent("PATCH", ONE)[1]!.body).toEqual({ host: "db2.example.com", password: SECRET });
  });
});

describe("choosing a scope", () => {
  function row(name: string) {
    return screen.getByRole("checkbox", { name }).closest("tr")!;
  }

  it("lists what the connection offers, with an estimate marked as one and a missing count as unknown", async () => {
    open(<ScopePage />);
    expect(await screen.findByRole("heading", { name: "Scope of Warehouse" })).toBeInTheDocument();
    expect(screen.getAllByRole("checkbox")).toHaveLength(4);
    expect(row("customers")).toHaveTextContent("Table");
    expect(within(row("customers")).getByText("~1,200")).toBeInTheDocument();
    expect(within(row("order_lines")).getByText("48,213")).toBeInTheDocument();
    expect(within(row("orders")).getByText("~0")).toBeInTheDocument();
    expect(row("recent_orders")).toHaveTextContent("View");
    expect(within(row("recent_orders")).getByText("unknown")).toBeInTheDocument();
    expect(screen.getByText(/4 of 4 tables and views chosen/)).toBeInTheDocument();
    expect(screen.getByText(/An estimate of 0 does not mean the table is empty/)).toBeInTheDocument();
  });

  it("starts from the saved scope, and saves what is ticked and goes back to the connection", async () => {
    answers[`GET ${ONE}/scope`] = answer(200, { tables: ["orders"], changed_at: "2026-12-08T10:01:00Z", missing: [] });
    answers[`PUT ${ONE}/scope`] = answer(200, { tables: ["customers", "recent_orders"], changed_at: "x", missing: [] });
    open(<ScopePage />);
    expect(await screen.findByRole("checkbox", { name: "orders" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "customers" })).not.toBeChecked();
    await userEvent.click(screen.getByRole("checkbox", { name: "orders" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "recent_orders" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "customers" }));
    expect(screen.getByText(/2 of 4 tables and views chosen/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save scope" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/connections/c-1"));
    expect(sent("PUT", `${ONE}/scope`)[0]!.body).toEqual({ tables: ["customers", "recent_orders"] });
  });

  it("filters by name, and chooses or clears only what is shown", async () => {
    open(<ScopePage />);
    await userEvent.click(await screen.findByRole("button", { name: "Clear all shown" }));
    await userEvent.type(screen.getByLabelText("Show names containing"), "ORDER");
    expect(screen.getAllByRole("checkbox").map((c) => c.closest("tr")!.querySelector("span")!.textContent)).toEqual([
      "order_lines",
      "orders",
      "recent_orders",
    ]);
    expect(screen.getByText(/3 shown/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Choose all shown" }));
    await userEvent.clear(screen.getByLabelText("Show names containing"));
    expect(screen.getByRole("checkbox", { name: "customers" })).not.toBeChecked();
    expect(screen.getByText(/3 of 4 tables and views chosen/)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Show names containing"), "recent");
    await userEvent.click(screen.getByRole("button", { name: "Clear all shown" }));
    await userEvent.clear(screen.getByLabelText("Show names containing"));
    expect(screen.getByRole("checkbox", { name: "recent_orders" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "orders" })).toBeChecked();

    await userEvent.type(screen.getByLabelText("Show names containing"), "zzz");
    expect(screen.getByText("No table or view has a name containing that.")).toBeInTheDocument();
  });

  it("ticks every table when nothing was chosen yet, and says so", async () => {
    open(<ScopePage />);
    for (const name of ["customers", "order_lines", "orders", "recent_orders"]) {
      expect(await screen.findByRole("checkbox", { name })).toBeChecked();
    }
    expect(screen.getByText("Nothing was chosen yet, so every table and view starts ticked.")).toBeInTheDocument();
  });

  it("saves what is ticked and builds it, then goes back to the connection", async () => {
    answers[`PUT ${ONE}/scope`] = answer(200, { tables: ["customers", "order_lines", "orders"], changed_at: "x", missing: [] });
    answers[`POST ${ONE}/builds`] = answer(202, WAITING);
    open(<ScopePage />);
    await userEvent.click(await screen.findByRole("checkbox", { name: "recent_orders" }));
    await userEvent.click(screen.getByRole("button", { name: "Save and build" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/w/w-1/connections/c-1"));
    expect(sent("PUT", `${ONE}/scope`)[0]!.body).toEqual({ tables: ["customers", "order_lines", "orders"] });
    expect(sent("POST", `${ONE}/builds`)).toHaveLength(1);
    expect(calls.map((c) => `${c.method} ${c.path}`).filter((c) => !c.startsWith("GET"))).toEqual([
      `PUT ${ONE}/scope`,
      `POST ${ONE}/builds`,
    ]);
  });

  it("shows the API's reason when a build is refused, with the scope saved", async () => {
    answers[`PUT ${ONE}/scope`] = answer(200, { tables: ["orders"], changed_at: "x", missing: [] });
    answers[`POST ${ONE}/builds`] = failure(409, "not_tested", "The connection's latest test did not pass. Test it again before building.");
    open(<ScopePage />);
    await userEvent.click(await screen.findByRole("button", { name: "Save and build" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("latest test did not pass");
    expect(sent("PUT", `${ONE}/scope`)).toHaveLength(1);
    expect(router.push).not.toHaveBeenCalled();
  });

  it("cannot build nothing, or while a build is under way", async () => {
    open(<ScopePage />);
    await userEvent.click(await screen.findByRole("button", { name: "Clear all shown" }));
    expect(screen.getByRole("button", { name: "Save and build" })).toBeDisabled();
    cleanup();
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, latest_build: WAITING });
    open(<ScopePage />);
    expect(await screen.findByText(/A build of this connection is under way/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save and build" })).toBeDisabled();
  });

  it("says which chosen tables the database no longer has, and leaves them out when saving", async () => {
    answers[`GET ${ONE}/scope`] = answer(200, { tables: ["orders", "payroll"], changed_at: "x", missing: ["payroll"] });
    answers[`PUT ${ONE}/scope`] = answer(200, { tables: ["orders"], changed_at: "x", missing: [] });
    open(<ScopePage />);
    expect(await screen.findByText(/One chosen table is no longer in the database: payroll\./)).toBeInTheDocument();
    expect(screen.getByText(/1 of 4 tables and views chosen/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save scope" }));
    await waitFor(() => expect(sent("PUT", `${ONE}/scope`)).toHaveLength(1));
    expect(sent("PUT", `${ONE}/scope`)[0]!.body).toEqual({ tables: ["orders"] });
  });

  it("shows the API's reason when the scope is refused, and keeps what was ticked", async () => {
    answers[`PUT ${ONE}/scope`] = failure(422, "unknown_tables", "Not among this connection's tables and views: orders.");
    open(<ScopePage />);
    await userEvent.click(await screen.findByRole("checkbox", { name: "orders" }));
    await userEvent.click(screen.getByRole("button", { name: "Save scope" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not among this connection's tables and views: orders.");
    expect(screen.getByRole("checkbox", { name: "orders" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "customers" })).toBeChecked();
    expect(router.push).not.toHaveBeenCalled();
  });

  it("says there is nothing to choose from until a test has passed, and offers the test", async () => {
    answers[`GET ${ONE}/catalogue`] = answer(200, { read_at: null, tables: [], truncated: false });
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, latest_test: REFUSED });
    answers[`POST ${ONE}/tests`] = answer(202, QUEUED);
    open(<ScopePage />);
    expect(await screen.findByText(/tables have not been read yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save scope" })).not.toBeInTheDocument();
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, latest_test: QUEUED });
    await userEvent.click(screen.getByRole("button", { name: "Test the connection" }));
    expect(await screen.findByText(/The connection is being tested/)).toBeInTheDocument();
    // The test passes: the list appears without the page being asked.
    answers[`GET ${ONE}`] = answer(200, WAREHOUSE);
    answers[`GET ${ONE}/catalogue`] = answer(200, OFFERED);
    expect(await screen.findByRole("checkbox", { name: "customers" }, { timeout: 3000 })).toBeChecked();
  });

  it("keeps what is ticked when the list is read again", async () => {
    answers[`POST ${ONE}/tests`] = answer(202, QUEUED);
    open(<ScopePage />);
    await userEvent.click(await screen.findByRole("checkbox", { name: "customers" }));
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, latest_test: QUEUED });
    await userEvent.click(screen.getByRole("button", { name: "Read again" }));
    expect(await screen.findByRole("button", { name: "Reading" })).toBeDisabled();
    const more = [...OFFERED.tables, { name: "suppliers", is_view: false, columns: 3, rows: 12, rows_exact: true }];
    answers[`GET ${ONE}/catalogue`] = answer(200, { ...OFFERED, tables: more });
    answers[`GET ${ONE}`] = answer(200, WAREHOUSE);
    expect(await screen.findByRole("checkbox", { name: "suppliers" }, { timeout: 3000 })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "customers" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "orders" })).toBeChecked();
  });

  it("says when the database has more tables than are listed", async () => {
    answers[`GET ${ONE}/catalogue`] = answer(200, { ...OFFERED, truncated: true });
    open(<ScopePage />);
    expect(await screen.findByText(/has more tables and views than are listed here/)).toBeInTheDocument();
  });

  it("shows a viewer what is chosen and lets them change nothing", async () => {
    as("viewer");
    answers[`GET ${ONE}/scope`] = answer(200, { tables: ["orders"], changed_at: "x", missing: [] });
    open(<ScopePage />);
    expect(await screen.findByRole("checkbox", { name: "orders" })).toBeChecked();
    for (const box of screen.getAllByRole("checkbox")) expect(box).toBeDisabled();
    for (const name of ["Save and build", "Save scope", "Read again", "Choose all shown", "Clear all shown"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
    expect(screen.getByRole("link", { name: "Back" })).toHaveAttribute("href", "/w/w-1/connections/c-1");
  });

  it("is counted on the connection's page, with the way to it", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, scope_tables: 12 });
    const first = open(<ConnectionPage />);
    expect(await screen.findByText(/12 tables and views chosen for this workspace to use\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Choose tables and views" })).toHaveAttribute(
      "href",
      "/w/w-1/connections/c-1/scope",
    );
    first.unmount();
    as("viewer");
    answers[`GET ${ONE}`] = answer(200, WAREHOUSE);
    open(<ConnectionPage />);
    expect(await screen.findByText(/No table or view has been chosen yet\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See what is chosen" })).toBeInTheDocument();
  });

  it("writes counts the same way everywhere", () => {
    expect([rowsLabel(null, false), rowsLabel(1200, false), rowsLabel(1200, true), rowsLabel(0, false)]).toEqual([
      "unknown",
      "~1,200",
      "1,200",
      "~0",
    ]);
    expect([tablesAndViews(1), tablesAndViews(0), tablesAndViews(1234)]).toEqual([
      "1 table or view",
      "0 tables and views",
      "1,234 tables and views",
    ]);
  });
});

describe("a connection's graph", () => {
  it("says there is none yet, what building does, and sends an editor to choose its tables", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, scope_tables: 10 });
    open(<ConnectionPage />);
    expect(await screen.findByText(/No graph has been built yet\./)).toHaveTextContent(
      "Values of columns marked as personal data are not copied.",
    );
    expect(screen.getByRole("link", { name: "Build graph" })).toHaveAttribute("href", "/w/w-1/connections/c-1/scope");
    expect(sent("POST", `${ONE}/builds`)).toHaveLength(0);
  });

  it("cannot be built again while a build is under way", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, scope_tables: 10, latest_build: WAITING });
    open(<ConnectionPage />);
    expect(await screen.findByText("Waiting for the builder to take it.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Build graph" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Building the graph" })).toBeDisabled();
    expect(screen.queryByRole("link", { name: /Build/ })).not.toBeInTheDocument();
  });

  it("asks for a scope before a first build", async () => {
    open(<ConnectionPage />);
    expect(await screen.findByText(/No graph has been built yet\./)).toHaveTextContent(
      "Choose the tables and views to use first.",
    );
  });

  it("follows a build through its stages and shows the graph when it is done, without being asked", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...WAREHOUSE, scope_tables: 10, latest_build: READING });
    open(<ConnectionPage />);
    expect(await screen.findByText("Reading tables: 41 of 97 tables")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "Progress of this stage" });
    expect([bar.getAttribute("value"), bar.getAttribute("max")]).toEqual(["41", "97"]);
    answers[`GET ${ONE}`] = answer(200, {
      ...WAREHOUSE,
      scope_tables: 10,
      latest_build: { ...READING, stage: "writing the graph", done: 0, total: 0 },
    });
    expect(await screen.findByText("Writing the graph", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    answers[`GET ${ONE}`] = answer(200, WITH_GRAPH);
    expect(await screen.findByText(/Snapshot s-9044ad1/, {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Build again" })).toHaveAttribute("href", "/w/w-1/connections/c-1/scope");
    const asked = sent("GET", ONE).length;
    await new Promise((resolve) => setTimeout(resolve, 1300));
    expect(sent("GET", ONE).length).toBe(asked);
  });

  it("counts a column a person marked as personal data with those the rules marked", async () => {
    const marked = { ...BUILT, report: { ...REPORT, personal_by_person: 2 } };
    answers[`GET ${ONE}`] = answer(200, { ...WITH_GRAPH, graph: marked, latest_build: marked });
    open(<ConnectionPage />);
    expect(await screen.findByText(/1 by name, 0 by values, 2 by a person\. Their values are not in the graph\./)).toBeInTheDocument();
  });

  it("reports what a finished build put in the graph", async () => {
    answers[`GET ${ONE}`] = answer(200, WITH_GRAPH);
    open(<ConnectionPage />);
    expect(await screen.findByText("1,710 from 22 columns")).toBeInTheDocument();
    // The report is folded: the page leads with how the connection stands.
    const folded = screen.getByText("1,710 from 22 columns").closest("details")!;
    expect(folded).not.toHaveAttribute("open");
    expect(folded.querySelector("summary")).toHaveTextContent("Details of this build");
    expect(screen.getByText(/4, of which 3 strong enough to make tasks from/)).toBeInTheDocument();
    expect(screen.getByText(/1 by name, 0 by values\. Their values are not in the graph\./)).toBeInTheDocument();
    expect(screen.getByText("0.5 s and 47 queries to the database")).toBeInTheDocument();
    expect(screen.getByText("84 KB")).toBeInTheDocument();
    // A column a person marked is counted with the rest, not left out of the line.
    expect(screen.queryByText(/by a person/)).toBeNull();
    const roles = screen.getByRole("table", { name: "Columns by role" });
    expect(within(roles).getAllByRole("row").map((r) => r.textContent)).toEqual(["category22", "identifier15", "measure5"]);
    const left = screen.getByRole("table", { name: "Columns not indexed, and why" });
    expect(within(left).getByRole("row", { name: /marked as personal data/ })).toHaveTextContent("1");
    expect(screen.queryByText(/stopped short/)).not.toBeInTheDocument();
    expect(screen.queryByText(/The scope has changed/)).not.toBeInTheDocument();
  });

  it("says first which limits a build reached, and what was sampled or cut", async () => {
    const short = {
      ...REPORT,
      caps_reached: ["the cap of 300,000 values per connection (648,331 were there to index)"],
      columns_truncated: 19,
      tables_sampled: ["orders", "order_lines"],
      tables_without_checksum: 1,
    };
    const graph = { ...BUILT, report: short };
    answers[`GET ${ONE}`] = answer(200, { ...WITH_GRAPH, graph, latest_build: graph });
    open(<ConnectionPage />);
    const warning = (await screen.findByText(/stopped short of everything it could have read/)).closest("div")!;
    expect(warning).toHaveTextContent("the cap of 300,000 values per connection (648,331 were there to index)");
    expect(screen.getByText(/19 indexed columns have more distinct values than the limit/)).toBeInTheDocument();
    expect(screen.getByText("Read from a sample, not in full: orders, order_lines.")).toBeInTheDocument();
    expect(screen.getByText(/1 table or view has no checksum and is tracked by row count\./)).toBeInTheDocument();
  });

  it("keeps showing the graph when a later build fails, and says why that one failed", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...WITH_GRAPH, latest_build: BROKEN });
    answers[`GET ${ONE}/builds`] = answer(200, { builds: [BROKEN, BUILT, { ...BROKEN, id: "b-0", detail: "No answer." }] });
    open(<ConnectionPage />);
    expect(await screen.findByText("PostgreSQL: password authentication failed")).toBeInTheDocument();
    expect(screen.getByText("The graph below is unchanged.")).toBeInTheDocument();
    expect(screen.getByText(/Snapshot s-9044ad1/)).toBeInTheDocument();
    const earlier = screen.getByRole("table", { name: "Earlier builds" });
    expect(within(earlier).getAllByRole("row")).toHaveLength(2);
    expect(within(earlier).getByText("No answer.")).toBeInTheDocument();
  });

  it("says how many decisions are waiting for a build", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...WITH_GRAPH, decisions_waiting: 3 });
    const first = open(<ConnectionPage />);
    expect(await screen.findByText(/3 decisions are not in the graph yet\. Build again to apply them\./)).toBeInTheDocument();
    first.unmount();
    answers[`GET ${ONE}`] = answer(200, { ...WITH_GRAPH, decisions_waiting: 1 });
    open(<ConnectionPage />);
    expect(await screen.findByText(/1 decision is not in the graph yet\. Build again to apply it\./)).toBeInTheDocument();
  });

  it("says when the scope has changed since the graph was built", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...WITH_GRAPH, graph_is_of_scope: false });
    open(<ConnectionPage />);
    expect(await screen.findByText(/The scope has changed since this graph was built/)).toBeInTheDocument();
  });

  it("cancels a build, and says it is stopping until it has", async () => {
    answers[`GET ${ONE}`] = answer(200, { ...WITH_GRAPH, latest_build: READING });
    answers[`POST ${ONE}/builds/b-2/cancel`] = answer(200, { ...READING, cancel_requested: true });
    open(<ConnectionPage />);
    const cancel = await screen.findByRole("button", { name: "Cancel build" });
    expect(screen.getByText("The graph below stays in use until this build has finished.")).toBeInTheDocument();
    answers[`GET ${ONE}`] = answer(200, { ...WITH_GRAPH, latest_build: { ...READING, cancel_requested: true } });
    await userEvent.click(cancel);
    expect(await screen.findByRole("button", { name: "Stopping" })).toBeDisabled();
    expect(screen.getByText("Stopping at its next step.")).toBeInTheDocument();
    const cancelled = { ...READING, status: "cancelled", stage: "", done: 0, total: 0, detail: "Cancelled. The graph that was in use is unchanged.", finished_at: "2026-12-08T10:30:00Z" };
    answers[`GET ${ONE}`] = answer(200, { ...WITH_GRAPH, latest_build: cancelled });
    expect(await screen.findByText(/Cancelled\. The graph that was in use is unchanged\./, {}, { timeout: 3000 })).toBeInTheDocument();
    expect(sent("POST", `${ONE}/builds/b-2/cancel`)).toHaveLength(1);
  });

  it("shows a viewer the graph and a build under way, with nothing to press", async () => {
    as("viewer");
    answers[`GET ${ONE}`] = answer(200, { ...WITH_GRAPH, latest_build: READING });
    open(<ConnectionPage />);
    expect(await screen.findByText("Reading tables: 41 of 97 tables")).toBeInTheDocument();
    expect(screen.getByText("1,710 from 22 columns")).toBeInTheDocument();
    for (const name of ["Build again", "Build graph", "Cancel build"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
    }
  });

  it("is shown on the list: none, being built, or built from how many tables", async () => {
    answers[`GET ${LIST}`] = answer(200, {
      connections: [
        { ...WITH_GRAPH, id: "c-2", name: "Archive" },
        { ...WAREHOUSE, id: "c-3", name: "Busy", latest_build: READING },
        WAREHOUSE,
      ],
    });
    open(<Connections />);
    const rows = (await screen.findAllByRole("row")).slice(1);
    expect(rows[0]).toHaveTextContent("10 tables and views");
    expect(within(rows[1]!).getByText("Building")).toBeInTheDocument();
    expect(within(rows[2]!).getByText("None")).toBeInTheDocument();
  });

  it("puts a build's progress and a store's size in words", () => {
    expect(progressLabel(WAITING)).toBe("Waiting for the builder to take it.");
    expect(progressLabel({ ...READING, stage: "finding joins", done: 1200, total: 1741 })).toBe(
      "Finding joins: 1,200 of 1,741 pairs of columns",
    );
    expect(progressLabel({ ...READING, stage: "", done: 0, total: 0 })).toBe("Starting");
    expect(progressLabel({ ...READING, stage: "a stage this page has not heard of", done: 2, total: 5 })).toBe(
      "A stage this page has not heard of",
    );
    expect([sizeLabel(512), sizeLabel(86016), sizeLabel(11114906)]).toEqual(["512 bytes", "84 KB", "10.6 MB"]);
  });
});

describe("the words for a test", () => {
  it("names each way of ending, and calls one it does not know failed, not a guess", () => {
    expect(testLabel(null)).toBe("Not tested");
    expect(testLabel(QUEUED)).toBe("Testing");
    expect(testLabel(PASSED)).toBe("Connected");
    expect(testLabel({ ...REFUSED, outcome: "address_not_allowed" })).toBe("Address not allowed");
    expect(testLabel({ ...REFUSED, outcome: "not_picked_up" })).toBe("Not picked up");
    expect(testLabel({ ...REFUSED, outcome: "something_new" })).toBe("Failed");
    expect(testLabel({ ...REFUSED, outcome: null })).toBe("Failed");
  });

  it("says not known for what could not be told, and how long ago in whole units", () => {
    expect([known(true), known(false), known(null), known(undefined)]).toEqual(["Yes", "No", "Not known", "Not known"]);
    const now = Date.parse("2026-12-08T12:00:00Z");
    expect(ago("2026-12-08T11:59:58Z", now)).toBe("just now");
    expect(ago("2026-12-08T11:59:30Z", now)).toBe("30 seconds ago");
    expect(ago("2026-12-08T11:59:00Z", now)).toBe("1 minute ago");
    expect(ago("2026-12-08T09:00:00Z", now)).toBe("3 hours ago");
    expect(ago("2026-12-05T12:00:00Z", now)).toBe("3 days ago");
    expect(ago("2026-12-09T12:00:00Z", now)).toBe("just now");
  });
});
