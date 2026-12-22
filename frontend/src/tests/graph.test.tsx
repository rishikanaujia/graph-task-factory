// The pages of a connection's graph, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GraphJoins from "@/app/w/[workspaceId]/connections/[connectionId]/graph/joins/page";
import GraphTables from "@/app/w/[workspaceId]/connections/[connectionId]/graph/page";
import SearchPage from "@/app/w/[workspaceId]/connections/[connectionId]/graph/search/page";
import TablePage from "@/app/w/[workspaceId]/connections/[connectionId]/graph/table/page";
import ValuesPage from "@/app/w/[workspaceId]/connections/[connectionId]/graph/values/page";
import Graphs from "@/app/w/[workspaceId]/graph/page";
import { SessionProvider } from "@/components/session";
import { columnValues, joinEvidence, joinUse, markedBy, nullShare, percent } from "@/lib/graph";

const router = { replace: vi.fn(), push: vi.fn() };
let query = "";

const role = "viewer";

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => ({ workspaceId: "w-1", connectionId: "c-1" }),
  useSearchParams: () => new URLSearchParams(query),
  useSelectedLayoutSegment: () => "connections",
}));

const GRAPH = "/api/workspaces/w-1/connections/c-1/graph";
const PAGES = "/w/w-1/connections/c-1/graph";
const BUILD = {
  id: "b-1",
  built_at: "2026-12-08T10:00:00Z",
  snapshot: "s-9044ad1",
  scope_tables: 10,
  is_of_scope: true,
  decisions_waiting: 0,
};
const ORDERS = { name: "orders", is_view: false, columns: 7, rows: 20000, indexed_columns: 2, values: 9, joins: 3 };
const OPEN = { name: "open stores", is_view: true, columns: 3, rows: null, indexed_columns: 0, values: 0, joins: 0 };

const COLUMN = {
  name: "status",
  native_type: "text",
  data_type: "text",
  nullable: true,
  in_primary_key: false,
  role: "category",
  role_reason: "few distinct values",
  rows_read: 20000,
  non_null: 19000,
  distinct: 4,
  max_length: 9,
  avg_length: 6.5,
  sampled: false,
  indexed: true,
  not_indexed_reason: "",
  values_truncated: false,
  values: 4,
  personal_data: "",
  excluded: false,
  included: "",
  decision: null,
  waiting: false,
};
const ID = { ...COLUMN, name: "order_id", role: "identifier", role_reason: "named like a key", in_primary_key: true, indexed: false, not_indexed_reason: "role is identifier", values: 0, distinct: 20000, non_null: 20000 };
const EMAIL = { ...COLUMN, name: "email", role: "name", indexed: false, not_indexed_reason: "marked as personal data", values: 0, personal_data: "name: email" };
const UNREAD = { ...COLUMN, name: "notes", role: "unprofiled", role_reason: "not profiled", rows_read: null, non_null: null, distinct: null, indexed: false, not_indexed_reason: "the build's query cap was reached", values: 0 };

const FOUND = {
  from_table: "orders",
  from_column: "customer_id",
  to_table: "customers",
  to_column: "customer_id",
  origin: "inferred",
  status: "proposed",
  evidence: "name",
  measured: "source",
  shared: 940,
  overlap_from: 1,
  overlap_to: 0.94,
  unique_from: false,
  unique_to: true,
  cardinality: "many_to_one",
  confidence: 1,
  partial: false,
  blocked: null,
  usable: true,
  decision: null,
  waiting: false,
};
const DECLARED = { ...FOUND, from_column: "store_id", to_table: "stores", to_column: "store_id", origin: "declared", status: null, evidence: null, measured: null, shared: null, overlap_from: null, overlap_to: null, unique_from: null, unique_to: null, cardinality: null, confidence: null, partial: null };
const WEAK = { ...FOUND, from_column: "region", to_table: "regions", to_column: "region", overlap_from: 0.62, overlap_to: 0.5, unique_to: false, cardinality: "many_to_many", confidence: 0.53, usable: false };
const REJECTED = { ...FOUND, from_column: "status", to_table: "returns", to_column: "status", status: "rejected", usable: false };

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer>;
let asked: string[];
let sent: { method: string; path: string; body?: Record<string, unknown> }[];
const DECIDED = { joins: [], columns: [], descriptions: [], notes: [], waiting: 1, not_applied: [] };

function answer(status: number, body?: unknown): Answer {
  return { status, body };
}

function failure(status: number, code: string, message: string): Answer {
  return answer(status, { error: { code, message } });
}

beforeEach(() => {
  router.push.mockReset();
  query = "";
  asked = [];
  answers = {
    "/api/me": answer(200, { user: { id: "u-1", email: "ada@example.com", name: "Ada" }, workspaces: [{ id: "w-1", name: "Analytics", role }] }),
    [`${GRAPH}/tables`]: answer(200, { build: BUILD, tables: [ORDERS, OPEN] }),
  };
  sent = [];
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    if (method !== "GET") sent.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    else asked.push(path);
    const found = answers[method === "GET" ? path : `${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(JSON.stringify(found.body), { status: found.status });
  });
});

/** Sign in as an editor, who may decide. Called before a page is opened. */
function asEditor() {
  answers["/api/me"] = answer(200, {
    user: { id: "u-1", email: "ada@example.com", name: "Ada" },
    workspaces: [{ id: "w-1", name: "Analytics", role: "editor" }],
  });
}

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

describe("the graph's tables", () => {
  it("lists each table with what the graph holds of it, and says which build it was read from", async () => {
    open(<GraphTables />);
    expect(await screen.findByRole("heading", { name: "Graph" })).toBeInTheDocument();
    expect(screen.getByText(/from 10 tables and views\. Snapshot s-9044ad1\./)).toBeInTheDocument();
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]!).getByRole("link", { name: "orders" })).toHaveAttribute("href", `${PAGES}/table?name=orders`);
    expect(rows[0]).toHaveTextContent("20,000");
    expect(rows[0]).toHaveTextContent("in 2 columns");
    // A name with a space goes in the query string; a view with no count says unknown, not zero.
    expect(within(rows[1]!).getByRole("link", { name: "open stores" })).toHaveAttribute("href", `${PAGES}/table?name=open+stores`);
    expect(rows[1]).toHaveTextContent("view");
    expect(within(rows[1]!).getByText("unknown")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Joins" })).toHaveAttribute("href", `${PAGES}/joins`);
    expect(screen.queryByText(/The scope has changed/)).not.toBeInTheDocument();
  });

  it("says when the scope has changed since the graph was built", async () => {
    answers[`${GRAPH}/tables`] = answer(200, { build: { ...BUILD, is_of_scope: false }, tables: [ORDERS] });
    open(<GraphTables />);
    expect(await screen.findByText(/The scope has changed since this graph was built/)).toBeInTheDocument();
  });

  it("takes what is typed to the search page", async () => {
    open(<GraphTables />);
    await userEvent.type(await screen.findByLabelText("Find a value in any column"), " North & West ");
    await userEvent.click(screen.getByRole("button", { name: "Find" }));
    expect(router.push).toHaveBeenCalledWith(`${PAGES}/search?q=North+%26+West`);
  });

  it("says there is no graph yet and where to build one", async () => {
    answers[`${GRAPH}/tables`] = failure(409, "no_graph", "No graph has been built for this connection yet.");
    open(<GraphTables />);
    expect(await screen.findByRole("heading", { name: "No graph yet" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to the connection to build it" })).toHaveAttribute("href", "/w/w-1/connections/c-1");
  });

  it("says when the graph cannot be read just now, in the API's words", async () => {
    answers[`${GRAPH}/tables`] = failure(503, "graph_unavailable", "The graph cannot be read just now. Try again in a moment.");
    open(<GraphTables />);
    expect(await screen.findByRole("heading", { name: "The graph could not be read" })).toBeInTheDocument();
    expect(screen.getByText("The graph cannot be read just now. Try again in a moment.")).toBeInTheDocument();
  });

  it("says not found for a connection that is not there or is another workspace's", async () => {
    answers[`${GRAPH}/tables`] = failure(404, "not_found", "Not found.");
    open(<GraphTables />);
    expect(await screen.findByRole("heading", { name: "Not found" })).toBeInTheDocument();
  });
});

describe("one table", () => {
  beforeEach(() => {
    query = "name=orders";
    answers[`${GRAPH}/table?name=orders`] = answer(200, {
      build: BUILD,
      table: {
        name: "orders",
        is_view: false,
        rows: 20000,
        columns: [ID, COLUMN, EMAIL, UNREAD],
        joins: [DECLARED, FOUND],
        notes: [{ table: "orders", column: "", text: "One row for each order line.", author: "ada@example.com", waiting: false }],
        describes: [],
      },
    });
  });

  it("shows each column as the build found it, and what was not known as unknown", async () => {
    open(<TablePage />);
    expect(await screen.findByRole("heading", { name: "orders" })).toBeInTheDocument();
    expect(screen.getByText("A table of 4 columns and 20,000 rows.")).toBeInTheDocument();
    const columns = screen.getByRole("table", { name: "Columns" });
    const rows = within(columns).getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent("order_id");
    expect(rows[0]).toHaveTextContent("text, primary key");
    expect(rows[0]).toHaveTextContent("Not indexed: role is identifier");
    expect(rows[1]).toHaveTextContent("few distinct values");
    expect(rows[1]).toHaveTextContent("5%");
    expect(within(rows[1]!).getByRole("link", { name: "4 values" })).toHaveAttribute(
      "href",
      `${PAGES}/values?table=orders&column=status`,
    );
    expect(rows[2]).toHaveTextContent("Personal data (by its name: email); no values kept");
    expect(within(rows[2]!).queryByRole("link")).not.toBeInTheDocument();
    expect(within(rows[3]!).getAllByText("unknown")).toHaveLength(2);
    expect(rows[3]).toHaveTextContent("Not indexed: the build's query cap was reached");
  });

  it("shows the table's joins with their evidence, and what people noted", async () => {
    open(<TablePage />);
    expect(await screen.findByText("One row for each order line.")).toBeInTheDocument();
    expect(screen.getByText(/Noted by ada@example\.com\./)).toBeInTheDocument();
    expect(screen.getByText("The database declares it as a foreign key.")).toBeInTheDocument();
    expect(screen.getByText(/100% of orders\.customer_id's values are among customers\.customer_id's, 94% the other way\./)).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "customers" })[0]).toHaveAttribute("href", `${PAGES}/table?name=customers`);
  });

  it("says a table is not in the graph, without guessing why", async () => {
    query = "name=payroll";
    answers[`${GRAPH}/table?name=payroll`] = failure(404, "not_in_graph", "That table is not in this graph.");
    open(<TablePage />);
    expect(await screen.findByRole("heading", { name: "Not in this graph" })).toBeInTheDocument();
    expect(screen.getByText(/The table payroll is not in this graph\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "The graph's tables" })).toHaveAttribute("href", PAGES);
  });

  it("shows text from the database as text", async () => {
    const markup = '<img src=x onerror="alert(1)">';
    query = `name=${encodeURIComponent(markup)}`;
    answers[`${GRAPH}/table?${new URLSearchParams({ name: markup })}`] = answer(200, {
      build: BUILD,
      table: { name: markup, is_view: false, rows: 1, columns: [{ ...COLUMN, name: markup, role_reason: markup }], joins: [], notes: [{ table: markup, column: "", text: markup, author: "" }], describes: [] },
    });
    const { container } = open(<TablePage />);
    expect(await screen.findByRole("heading", { name: markup })).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });
});

describe("a column's values", () => {
  const values = (from: number, n: number) => Array.from({ length: n }, (_, i) => ({ value: `Value ${from + i}`, rows: 1000 - from - i }));

  it("shows a page of values with the rows holding each, and the way to the next", async () => {
    query = "table=orders&column=status";
    answers[`${GRAPH}/values?table=orders&column=status&offset=0`] = answer(200, {
      build: BUILD,
      page: { table: "orders", column: "status", total: 250, offset: 0, values: values(1, 100) },
    });
    open(<ValuesPage />);
    expect(await screen.findByRole("heading", { name: "orders.status" })).toBeInTheDocument();
    expect(screen.getByText(/Values 1 to 100 of the 250 in the graph/)).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(101);
    expect(screen.getByRole("link", { name: "Value 1" })).toHaveAttribute("href", `${PAGES}/search?q=Value+1`);
    expect(screen.getByRole("link", { name: "More values" })).toHaveAttribute(
      "href",
      `${PAGES}/values?table=orders&column=status&offset=100`,
    );
    expect(screen.queryByRole("link", { name: "Earlier values" })).not.toBeInTheDocument();
  });

  it("asks for the page in the address, and offers the earlier one from the last", async () => {
    query = "table=orders&column=status&offset=200";
    answers[`${GRAPH}/values?table=orders&column=status&offset=200`] = answer(200, {
      build: BUILD,
      page: { table: "orders", column: "status", total: 250, offset: 200, values: values(201, 50) },
    });
    open(<ValuesPage />);
    expect(await screen.findByText(/Values 201 to 250 of the 250/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Earlier values" })).toHaveAttribute(
      "href",
      `${PAGES}/values?table=orders&column=status&offset=100`,
    );
    expect(screen.queryByRole("link", { name: "More values" })).not.toBeInTheDocument();
  });

  it("says when a column has no values in the graph", async () => {
    query = "table=orders&column=email";
    answers[`${GRAPH}/values?table=orders&column=email&offset=0`] = answer(200, {
      build: BUILD,
      page: { table: "orders", column: "email", total: 0, offset: 0, values: [] },
    });
    open(<ValuesPage />);
    expect(await screen.findByText("No value of this column is in the graph.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});

describe("the joins", () => {
  it("lists every join with where it came from, its evidence and whether it is used", async () => {
    answers[`${GRAPH}/joins`] = answer(200, { build: BUILD, joins: [DECLARED, FOUND, WEAK, REJECTED] });
    open(<GraphJoins />);
    expect(await screen.findByText(/4 joins, of which 2 are used to make tasks/)).toBeInTheDocument();
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent("Declared by the database");
    expect(within(rows[0]!).getByText("Used")).toBeInTheDocument();
    expect(rows[0]).not.toHaveTextContent("Used for tasks");
    expect(rows[1]).toHaveTextContent("Found by the build");
    expect(rows[1]).toHaveTextContent("Confidence 100%");
    expect(rows[1]).toHaveTextContent("customers.customer_id is unique.");
    expect(rows[1]).toHaveTextContent("Proposed because the two columns have the same name.");
    expect(rows[2]).toHaveTextContent("Confidence 53%");
    expect(rows[2]).toHaveTextContent("Neither side is unique.");
    expect(rows[2]).toHaveTextContent("Not used: the evidence is too weak");
    expect(rows[3]).toHaveTextContent("Rejected by a person; never used");
  });

  it("says when there is none", async () => {
    answers[`${GRAPH}/joins`] = answer(200, { build: BUILD, joins: [] });
    open(<GraphJoins />);
    expect(await screen.findByText("No join here, declared or found.")).toBeInTheDocument();
  });
});

describe("deciding about joins", () => {
  beforeEach(() => {
    answers[`${GRAPH}/joins`] = answer(200, { build: BUILD, joins: [DECLARED, FOUND, WEAK] });
    answers[`PUT ${GRAPH}/joins/decision`] = answer(200, DECIDED);
  });

  it("gives a viewer the joins and nothing to decide with", async () => {
    open(<GraphJoins />);
    expect(await screen.findByText(/3 joins, of which 2 are used/)).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Decide" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Reject/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Add a join" })).not.toBeInTheDocument();
  });

  it("lets an editor reject a join, sends which, and shows the decision as it then stands", async () => {
    asEditor();
    open(<GraphJoins />);
    const reject = await screen.findByRole("button", {
      name: "Reject the join between orders.customer_id and customers.customer_id",
    });
    const decided = { ...FOUND, status: "rejected", decision: "rejected", waiting: true };
    answers[`${GRAPH}/joins`] = answer(200, { build: { ...BUILD, decisions_waiting: 1 }, joins: [DECLARED, decided, WEAK] });
    await userEvent.click(reject);

    expect(await screen.findByText("Rejected by a person; still used until the next build")).toBeInTheDocument();
    expect(sent).toEqual([
      {
        method: "PUT",
        path: `${GRAPH}/joins/decision`,
        body: { from_table: "orders", from_column: "customer_id", to_table: "customers", to_column: "customer_id", decision: "rejected" },
      },
    ]);
    expect(screen.getByText(/1 decision is not in the graph yet\./)).toBeInTheDocument();
    // The decision can be taken back from the same place.
    await userEvent.click(
      screen.getByRole("button", { name: "Withdraw the decision about orders.customer_id and customers.customer_id" }),
    );
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]!.body).toMatchObject({ from_column: "customer_id", decision: null });
  });

  it("offers to confirm a join the build found, and only to reject one the database declares", async () => {
    asEditor();
    open(<GraphJoins />);
    const rows = (await screen.findAllByRole("row")).slice(1);
    expect(within(rows[0]!).queryByRole("button", { name: /^Confirm/ })).not.toBeInTheDocument();
    expect(within(rows[0]!).getByRole("button", { name: /^Reject/ })).toBeInTheDocument();
    await userEvent.click(within(rows[2]!).getByRole("button", { name: /^Confirm the join between orders\.region/ }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]!.body).toMatchObject({ from_column: "region", to_table: "regions", decision: "confirmed" });
  });

  it("shows the API's reason when a decision is refused", async () => {
    asEditor();
    answers[`PUT ${GRAPH}/joins/decision`] = failure(404, "not_in_graph", "That column is not in this graph.");
    open(<GraphJoins />);
    await userEvent.click((await screen.findAllByRole("button", { name: /^Reject/ }))[0]!);
    expect(await screen.findByRole("alert")).toHaveTextContent("That column is not in this graph.");
  });

  it("adds a join between two columns chosen from the graph", async () => {
    asEditor();
    const customers = { name: "customers", is_view: false, rows: 3000, columns: [{ ...COLUMN, name: "customer_id" }, { ...COLUMN, name: "tier" }], joins: [], notes: [], describes: [] };
    const orders = { name: "orders", is_view: false, rows: 20000, columns: [{ ...COLUMN, name: "loyalty" }], joins: [], notes: [], describes: [] };
    answers[`${GRAPH}/tables`] = answer(200, { build: BUILD, tables: [ORDERS, { ...ORDERS, name: "customers" }] });
    answers[`${GRAPH}/table?name=orders`] = answer(200, { build: BUILD, table: orders });
    answers[`${GRAPH}/table?name=customers`] = answer(200, { build: BUILD, table: customers });
    answers[`POST ${GRAPH}/joins`] = answer(200, DECIDED);
    open(<GraphJoins />);

    const add = await screen.findByRole("button", { name: "Add join" });
    expect(add).toBeDisabled();
    const [one, other] = screen.getAllByRole("group");
    await userEvent.selectOptions(within(one!).getByLabelText("Table"), "orders");
    await userEvent.selectOptions(await within(one!).findByLabelText("Column"), await within(one!).findByRole("option", { name: "loyalty" }));
    await userEvent.selectOptions(within(other!).getByLabelText("Table"), "customers");
    await userEvent.selectOptions(within(other!).getByLabelText("Column"), await within(other!).findByRole("option", { name: "tier" }));
    expect(add).toBeEnabled();
    await userEvent.click(add);
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toEqual({
      method: "POST",
      path: `${GRAPH}/joins`,
      body: { from_table: "orders", from_column: "loyalty", to_table: "customers", to_column: "tier" },
    });
  });

  it("shows a join a person added, without figures, until a build measures it", async () => {
    const added = { ...FOUND, from_column: "loyalty", to_column: "tier", origin: "recorded", status: "confirmed", evidence: "person", measured: null, overlap_from: null, overlap_to: null, confidence: null, usable: false, decision: "added", waiting: true };
    answers[`${GRAPH}/joins`] = answer(200, { build: { ...BUILD, decisions_waiting: 1 }, joins: [added] });
    asEditor();
    open(<GraphJoins />);
    const row = (await screen.findAllByRole("row"))[1]!;
    expect(row).toHaveTextContent("Added by a person");
    expect(row).toHaveTextContent("It could not be measured, so there are no figures for it.");
    expect(row).toHaveTextContent("Added by a person; measured and used from the next build");
    expect(within(row).getByRole("button", { name: /^Withdraw/ })).toHaveTextContent("Remove");
  });
});

describe("deciding about a column, and noting", () => {
  const table = (columns: unknown[], notes: unknown[] = [], describes: unknown[] = []) => ({ name: "orders", is_view: false, rows: 20000, columns, joins: [], notes, describes });

  beforeEach(() => {
    query = "name=orders";
    answers[`${GRAPH}/table?name=orders`] = answer(200, { build: BUILD, table: table([COLUMN, EMAIL]) });
    answers[`PUT ${GRAPH}/columns/decision`] = answer(200, DECIDED);
    answers[`PUT ${GRAPH}/notes`] = answer(200, DECIDED);
  });

  it("gives a viewer the table and nothing to decide with", async () => {
    open(<TablePage />);
    expect(await screen.findByRole("heading", { name: "orders" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Exclude/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Write a note" })).not.toBeInTheDocument();
  });

  it("lets an editor exclude a column, and shows that it waits for a build while its values are still there", async () => {
    asEditor();
    open(<TablePage />);
    const exclude = await screen.findByRole("button", { name: "Exclude status" });
    const excluded = { ...COLUMN, decision: "excluded", waiting: true };
    answers[`${GRAPH}/table?name=orders`] = answer(200, { build: { ...BUILD, decisions_waiting: 1 }, table: table([excluded, EMAIL]) });
    await userEvent.click(exclude);
    expect(await screen.findByText("Excluded by a person; takes effect at the next build")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "4 values" })).toBeInTheDocument();
    expect(sent[0]).toEqual({ method: "PUT", path: `${GRAPH}/columns/decision`, body: { table: "orders", column: "status", decision: "excluded" } });
    await userEvent.click(screen.getByRole("button", { name: "Withdraw the decision about status" }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]!.body).toEqual({ table: "orders", column: "status", decision: null });
  });

  it("offers to overrule the rules either way: mark a column they missed, include one they marked", async () => {
    asEditor();
    open(<TablePage />);
    await userEvent.click(await screen.findByRole("button", { name: "Mark status as personal data" }));
    await userEvent.click(screen.getByRole("button", { name: "Say email is not personal data" }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent.map((s) => s.body)).toEqual([
      { table: "orders", column: "status", decision: "marked" },
      { table: "orders", column: "email", decision: "included" },
    ]);
    expect(screen.queryByRole("button", { name: "Mark email as personal data" })).not.toBeInTheDocument();
  });

  it("writes a note on the table or on a column, starting from the note that is there", async () => {
    asEditor();
    const notes = [
      { table: "orders", column: "", text: "One row for each order line.", author: "ada@example.com", waiting: false },
      { table: "orders", column: "status", text: "Four values.", author: "", waiting: true },
    ];
    answers[`${GRAPH}/table?name=orders`] = answer(200, { build: BUILD, table: table([COLUMN, EMAIL], notes) });
    open(<TablePage />);
    const note = await screen.findByLabelText("Note");
    expect(note).toHaveValue("One row for each order line.");
    expect(screen.getByText("The designer sees it from the next build.")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("About"), "status");
    expect(note).toHaveValue("Four values.");
    await userEvent.selectOptions(screen.getByLabelText("About"), "email");
    expect(note).toHaveValue("");
    await userEvent.type(note, "Marked by its name.");
    await userEvent.click(screen.getByRole("button", { name: "Save note" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toEqual({ method: "PUT", path: `${GRAPH}/notes`, body: { table: "orders", column: "email", text: "Marked by its name." } });
  });
});

describe("codes and what they mean", () => {
  const MEANINGS = [{ code: "D", meaning: "Delivered" }, { code: "<b>O</b>", meaning: "<i>Open</i>" }];
  const PAIR = { code: "status", description: "status_name", status: "linked", codes: 40, meanings: MEANINGS, decision: null, waiting: false, meanings_hidden: false };
  const table = (describes: unknown[]) => ({ name: "orders", is_view: false, rows: 20000, columns: [COLUMN], joins: [], notes: [], describes });

  beforeEach(() => {
    query = "name=orders";
    answers[`${GRAPH}/table?name=orders`] = answer(200, { build: BUILD, table: table([PAIR]) });
    answers[`PUT ${GRAPH}/descriptions/decision`] = answer(200, DECIDED);
  });

  it("shows each pair with its first codes and meanings, as text, and gives a viewer nothing to decide with", async () => {
    open(<TablePage />);
    expect(await screen.findByRole("heading", { name: "status → status_name" })).toBeInTheDocument();
    expect(screen.getByText("40 codes. Used to say what a code means.")).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "The first 2 codes" })).toBeInTheDocument();
    expect(screen.getByText("<i>Open</i>")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Reject/ })).not.toBeInTheDocument();
  });

  it("lets an editor reject a pair and withdraw that, saying it waits for the next build", async () => {
    asEditor();
    open(<TablePage />);
    const reject = await screen.findByRole("button", { name: "Reject status_name as what status means" });
    answers[`${GRAPH}/table?name=orders`] = answer(200, { build: BUILD, table: table([{ ...PAIR, decision: "rejected", waiting: true }]) });
    await userEvent.click(reject);
    expect(await screen.findByText("40 codes. Rejected by a person; no longer used from the next build.")).toBeInTheDocument();
    expect(sent[0]).toEqual({
      method: "PUT",
      path: `${GRAPH}/descriptions/decision`,
      body: { table: "orders", code: "status", description: "status_name", decision: "rejected" },
    });
    await userEvent.click(screen.getByRole("button", { name: "Withdraw the rejection of status_name for status" }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]!.body).toEqual({ table: "orders", code: "status", description: "status_name", decision: null });
  });

  it("shows no meanings once a column of the pair is off limits", async () => {
    answers[`${GRAPH}/table?name=orders`] = answer(200, { build: BUILD, table: table([{ ...PAIR, meanings: [], meanings_hidden: true }]) });
    open(<TablePage />);
    expect(await screen.findByText(/its meanings are not shown/)).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: /codes/ })).not.toBeInTheDocument();
  });

  it("shows nothing about codes for a table that has none", async () => {
    answers[`${GRAPH}/table?name=orders`] = answer(200, { build: BUILD, table: table([]) });
    open(<TablePage />);
    expect(await screen.findByRole("heading", { name: "orders" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Codes and what they mean" })).not.toBeInTheDocument();
  });
});

describe("finding a value", () => {
  it("shows every column that holds it with the stored spelling, then values that hold a word of it", async () => {
    query = "q=north";
    answers[`${GRAPH}/search?q=north`] = answer(200, {
      build: BUILD,
      result: {
        query: "north",
        exact: [
          { table: "regions", column: "region", stored: "North", rows: 1, role: "category" },
          { table: "stores", column: "area", stored: "NORTH", rows: 12, role: "category" },
        ],
        similar: [{ value: "north west", homes: [{ table: "regions", column: "region", stored: "North West", rows: 1, role: "category" }] }],
      },
    });
    open(<SearchPage />);
    expect(await screen.findByRole("heading", { name: "2 columns hold exactly that" })).toBeInTheDocument();
    const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent("North");
    expect(rows[1]).toHaveTextContent("NORTH");
    expect(rows[1]).toHaveTextContent("12");
    expect(screen.getByRole("link", { name: "North West" })).toHaveAttribute("href", `${PAGES}/search?q=North+West`);
    expect(screen.getByLabelText("A value, as it might be stored")).toHaveValue("north");
  });

  it("says when no column holds it, and which columns are searched", async () => {
    query = "q=zzz";
    answers[`${GRAPH}/search?q=zzz`] = answer(200, { build: BUILD, result: { query: "zzz", exact: [], similar: [] } });
    open(<SearchPage />);
    expect(await screen.findByRole("heading", { name: "No column holds exactly that" })).toBeInTheDocument();
    expect(screen.getByText(/Only indexed columns are searched/)).toBeInTheDocument();
  });

  it("asks nothing until something is typed, and then goes to its address", async () => {
    open(<SearchPage />);
    expect(screen.getByText("Type a value to see every column that holds it.")).toBeInTheDocument();
    expect(asked.filter((p) => p.includes("/search"))).toEqual([]);
    await userEvent.type(screen.getByLabelText("A value, as it might be stored"), "Mathematics");
    await userEvent.click(screen.getByRole("button", { name: "Find" }));
    expect(router.push).toHaveBeenCalledWith(`${PAGES}/search?q=Mathematics`);
  });
});

describe("the Graph section", () => {
  const connection = { id: "c-1", name: "Warehouse", latest_test: null, latest_build: null, graph: null };
  const built = { id: "b-1", status: "succeeded", scope_tables: 10, requested_at: "2026-12-08T10:00:00Z", finished_at: "2026-12-08T10:00:02Z" };

  it("lists each connection with the way to its graph, or says it is not built", async () => {
    answers["/api/workspaces/w-1/connections"] = answer(200, {
      connections: [
        { ...connection, graph: built, latest_build: built },
        { ...connection, id: "c-2", name: "Archive" },
        { ...connection, id: "c-3", name: "Busy", latest_build: { ...built, id: "b-9", status: "running" } },
      ],
    });
    open(<Graphs />);
    const rows = (await screen.findAllByRole("row")).slice(1);
    expect(within(rows[0]!).getByRole("link", { name: "Open the graph" })).toHaveAttribute("href", PAGES);
    expect(rows[0]).toHaveTextContent("10 tables and views");
    expect(within(rows[1]!).getByText("Not built yet")).toBeInTheDocument();
    expect(within(rows[2]!).getByText("Building")).toBeInTheDocument();
  });

  it("gives an editor the way to build each graph, through choosing its tables", async () => {
    asEditor();
    answers["/api/workspaces/w-1/connections"] = answer(200, {
      connections: [
        { ...connection, graph: built, latest_build: built },
        { ...connection, id: "c-2", name: "Archive" },
        { ...connection, id: "c-3", name: "Busy", latest_build: { ...built, id: "b-9", status: "running" } },
      ],
    });
    open(<Graphs />);
    const rows = (await screen.findAllByRole("row")).slice(1);
    expect(await within(rows[0]!).findByRole("link", { name: "Build again: Warehouse" })).toHaveAttribute(
      "href",
      "/w/w-1/connections/c-1/scope",
    );
    expect(within(rows[1]!).getByRole("link", { name: "Build graph: Archive" })).toHaveAttribute(
      "href",
      "/w/w-1/connections/c-2/scope",
    );
    expect(within(rows[2]!).getByRole("button", { name: "Build graph" })).toBeDisabled();
  });

  it("gives a viewer no way to build", async () => {
    answers["/api/workspaces/w-1/connections"] = answer(200, { connections: [{ ...connection, id: "c-2", name: "Archive" }] });
    open(<Graphs />);
    expect(await screen.findByText("Not built yet")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Build/ })).not.toBeInTheDocument();
  });

  it("says there is no connection yet", async () => {
    answers["/api/workspaces/w-1/connections"] = answer(200, { connections: [] });
    open(<Graphs />);
    await waitFor(() => expect(screen.getByText(/There is no connection yet, so there is no graph\./)).toBeInTheDocument());
  });
});

describe("the words for a join and a column", () => {
  it("writes a share as a whole percentage, and never rounds just under all up to all", () => {
    expect([percent(1), percent(0.94), percent(0.999), percent(0.004), percent(0)]).toEqual(["100%", "94%", "99%", "0%", "0%"]);
  });

  it("says what was measured, and says so when nothing was", () => {
    expect(joinEvidence(DECLARED)).toBe("The database declares it as a foreign key.");
    expect(joinEvidence({ ...FOUND, partial: true, evidence: "key name" })).toBe(
      "100% of orders.customer_id's values are among customers.customer_id's, 94% the other way. customers.customer_id is unique. Measured on a sample of each side's values. Proposed because the column is named for the other table's key.",
    );
    const unmeasured = { ...FOUND, origin: "recorded", status: "confirmed", evidence: "person", measured: "not measured", overlap_from: null, overlap_to: null, confidence: null };
    expect(joinEvidence(unmeasured)).toBe("It could not be measured, so there are no figures for it. Proposed because a person said so.");
    expect(joinUse(unmeasured)).toBe("Confirmed by a person; used for tasks");
    expect(joinUse({ ...FOUND, usable: false, blocked: "a column is marked as personal data, which may not be a join key" })).toBe(
      "Not used: a column is marked as personal data, which may not be a join key",
    );
  });

  it("says why a column has no values, and how many it has", () => {
    expect(columnValues(COLUMN)).toBe("4 values");
    expect(columnValues({ ...COLUMN, values: 1 })).toBe("1 value");
    expect(columnValues({ ...COLUMN, values: 5000, values_truncated: true })).toBe("5,000 values, the most frequent");
    expect(columnValues({ ...COLUMN, excluded: true, indexed: false })).toBe("Excluded by a person");
    expect(columnValues({ ...EMAIL, personal_data: "person: marked" })).toBe("Personal data (marked by a person); no values kept");
    expect(markedBy("values: phone number")).toBe("by its values: phone number");
    expect([nullShare(COLUMN), nullShare(UNREAD), nullShare({ ...COLUMN, rows_read: 0, non_null: 0 })]).toEqual(["5%", "unknown", "no rows"]);
  });
});
