// The picture of a connection's graph (slice R9): how each join is drawn, what
// is drawn, that the layout is the same every time, and the page itself with
// the API replaced by fixed answers.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { GraphJoin } from "@/api/client";
import GraphPicture from "@/app/w/[workspaceId]/connections/[connectionId]/graph/picture/page";
import GraphTables from "@/app/w/[workspaceId]/connections/[connectionId]/graph/page";
import { SessionProvider } from "@/components/session";
import { layout, lineOf, MOST_TABLES_DRAWN, picture, type TableSummary } from "@/lib/graphPicture";

const router = { replace: vi.fn(), push: vi.fn() };

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => ({ workspaceId: "w-1", connectionId: "c-1" }),
  useSearchParams: () => new URLSearchParams(""),
  useSelectedLayoutSegment: () => "connections",
}));

const GRAPH = "/api/workspaces/w-1/connections/c-1/graph";
const PAGES = "/w/w-1/connections/c-1/graph";
const BUILD = {
  id: "b-1",
  built_at: "2026-12-08T10:00:00Z",
  snapshot: "s-9044ad1",
  scope_tables: 5,
  is_of_scope: true,
  decisions_waiting: 0,
};

function table(name: string, rows: number | null = 100, is_view = false): TableSummary {
  return { name, is_view, columns: 4, rows, indexed_columns: 1, values: 3, joins: 1 };
}

const TABLES = [table("orders", 20000), table("customers", 940), table("stores", 120), table("regions", 8), table("open stores", null, true)];

const FOUND: GraphJoin = {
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
const DECLARED: GraphJoin = { ...FOUND, from_column: "store_id", to_table: "stores", to_column: "store_id", origin: "declared", status: null, evidence: null, confidence: null };
const CONFIRMED: GraphJoin = { ...FOUND, from_table: "stores", from_column: "region_code", to_table: "regions", to_column: "region_code", status: "confirmed", decision: "confirmed" };
const WEAK: GraphJoin = { ...FOUND, from_column: "region", to_table: "regions", to_column: "region", confidence: 0.53, usable: false };
const BLOCKED: GraphJoin = { ...FOUND, from_column: "note", to_table: "regions", to_column: "note", blocked: "a column marked as personal data", usable: false };
const REJECTED: GraphJoin = { ...FOUND, from_column: "status", to_table: "open stores", to_column: "status", status: "rejected", decision: "rejected", usable: false };
const WAITING: GraphJoin = { ...WEAK, from_table: "customers", from_column: "region", to_table: "regions", to_column: "region", decision: "confirmed", status: "confirmed", waiting: true };
const ITSELF: GraphJoin = { ...FOUND, from_table: "customers", from_column: "referred_by", to_table: "customers", to_column: "customer_id" };

describe("how a join is drawn", () => {
  it("is solid when declared or confirmed and used, dashed when found and used", () => {
    expect(lineOf(DECLARED)).toBe("trusted");
    expect(lineOf(CONFIRMED)).toBe("trusted");
    expect(lineOf(FOUND)).toBe("found");
  });

  it("is faint when not used, whether the evidence is weak or it is blocked, and rejected apart", () => {
    expect(lineOf(WEAK)).toBe("unused");
    expect(lineOf(BLOCKED)).toBe("unused");
    expect(lineOf(REJECTED)).toBe("rejected");
  });

  it("shows a decision the graph does not have yet as waiting, whatever the decision", () => {
    expect(lineOf(WAITING)).toBe("waiting");
    expect(lineOf({ ...REJECTED, waiting: true, usable: true })).toBe("waiting");
    expect(lineOf({ ...FOUND, decision: null, waiting: true })).toBe("waiting");
  });
});

describe("what is drawn", () => {
  it("draws only joins used for tasks and decisions waiting, unless every join is asked for", () => {
    const joins = [FOUND, DECLARED, WEAK, REJECTED, WAITING];
    const first = picture(TABLES, joins);
    expect(first.leftOut).toBe(2);
    expect(first.arrows.map((a) => a.line).sort()).toEqual(["found", "trusted", "waiting"]);
    const every = picture(TABLES, joins, { every: true });
    expect(every.leftOut).toBe(0);
    expect(every.arrows).toHaveLength(5);
  });

  it("draws two tables joined on several pairs of columns as one arrow, the most trusted, naming every pair", () => {
    const shown = picture(TABLES, [WEAK, CONFIRMED, BLOCKED], { every: true });
    const arrow = shown.arrows.find((a) => a.from === "stores" || a.to === "stores");
    expect(arrow?.line).toBe("trusted");
    const both = shown.arrows.find((a) => a.key === "orders\u0000regions");
    expect(both?.line).toBe("unused");
    expect(both?.pairs).toHaveLength(2);
    expect(both?.pairs.join(" ")).toContain("orders.region to regions.region");
  });

  it("notes a join of a table to itself on its box, not as an arrow", () => {
    const shown = picture(TABLES, [ITSELF]);
    expect(shown.arrows).toHaveLength(0);
    expect(shown.boxes.find((b) => b.name === "customers")?.toItself).toHaveLength(1);
  });

  it("keeps a focused table and the tables it joins, and nothing else", () => {
    const shown = picture(TABLES, [FOUND, DECLARED, CONFIRMED], { focus: "orders" });
    expect(shown.boxes.map((b) => b.name)).toEqual(["customers", "orders", "stores"]);
    expect(shown.arrows).toHaveLength(2);
  });

  it("leaves out a join to a table the graph does not list", () => {
    const shown = picture(TABLES, [{ ...FOUND, to_table: "gone" }]);
    expect(shown.arrows).toHaveLength(0);
  });
});

describe("the layout", () => {
  it("is the same every time, and whatever order the tables and joins came in", () => {
    const joins = [FOUND, DECLARED, CONFIRMED, WAITING];
    const once = picture(TABLES, joins);
    const again = picture([...TABLES].reverse(), [...joins].reverse());
    expect(layout(again.boxes, again.arrows)).toEqual(layout(once.boxes, once.arrows));
  });

  it("puts every box inside the picture, none on top of another", () => {
    const shown = picture(TABLES, [FOUND, DECLARED, CONFIRMED]);
    const placed = layout(shown.boxes, shown.arrows);
    for (const b of placed.boxes) {
      expect(b.x - b.width / 2).toBeGreaterThanOrEqual(0);
      expect(b.y + b.height / 2).toBeLessThanOrEqual(placed.height);
    }
    for (const a of placed.boxes) {
      for (const b of placed.boxes) {
        if (a === b) continue;
        const apart = Math.abs(a.x - b.x) >= (a.width + b.width) / 2 || Math.abs(a.y - b.y) >= (a.height + b.height) / 2;
        expect(apart).toBe(true);
      }
    }
  });

  it("draws nothing for no tables", () => {
    expect(layout([], [])).toEqual({ boxes: [], arrows: [], width: 0, height: 0 });
  });
});

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer>;

beforeEach(() => {
  router.push.mockReset();
  answers = {
    "/api/me": {
      status: 200,
      body: { user: { id: "u-1", email: "ada@example.com", name: "Ada" }, workspaces: [{ id: "w-1", name: "Analytics", role: "viewer" }] },
    },
    [`${GRAPH}/tables`]: { status: 200, body: { build: BUILD, tables: TABLES } },
    [`${GRAPH}/joins`]: { status: 200, body: { build: BUILD, joins: [FOUND, DECLARED, WEAK, REJECTED, WAITING] } },
  };
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    const found = answers[method === "GET" ? path : `${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(JSON.stringify(found.body), { status: found.status });
  });
});

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

describe("the picture's page", () => {
  it("draws the joins used for tasks and a decision waiting, and says how many are not shown", async () => {
    open(<GraphPicture />);
    expect(await screen.findByRole("heading", { name: "Picture of the graph" })).toBeInTheDocument();
    const lines = screen.getAllByTestId("arrow").map((a) => a.getAttribute("data-line"));
    expect(lines.sort()).toEqual(["found", "trusted", "waiting"]);
    expect(screen.getByText(/2 joins are not used for tasks and not shown/)).toBeInTheDocument();
  });

  it("brings back the joins not used when asked", async () => {
    open(<GraphPicture />);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Also show joins not used for tasks" }));
    const lines = screen.getAllByTestId("arrow").map((a) => a.getAttribute("data-line"));
    expect(lines.sort()).toEqual(["found", "rejected", "trusted", "unused", "waiting"]);
  });

  it("opens a table's page from its box, with the mouse or the keyboard", async () => {
    open(<GraphPicture />);
    const box = await screen.findByRole("link", { name: "orders, 20,000 rows" });
    await userEvent.click(box);
    expect(router.push).toHaveBeenCalledWith(`${PAGES}/table?name=orders`);
    box.focus();
    await userEvent.keyboard("{Enter}");
    expect(router.push).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("link", { name: "open stores, a view, rows unknown" })).toBeInTheDocument();
  });

  it("draws one table and the tables it joins when one is chosen", async () => {
    open(<GraphPicture />);
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Tables shown" }), "stores");
    const drawing = screen.getByRole("group", { name: /Tables and the joins between them/ });
    const boxes = within(drawing).getAllByRole("link").map((b) => b.getAttribute("aria-label"));
    expect(boxes).toEqual(["orders, 20,000 rows", "stores, 120 rows"]);
  });

  it("asks for a table instead of drawing more tables than it draws at once", async () => {
    const many = Array.from({ length: MOST_TABLES_DRAWN + 1 }, (_, i) => table(`t${String(i).padStart(3, "0")}`));
    answers[`${GRAPH}/tables`] = { status: 200, body: { build: BUILD, tables: many } };
    answers[`${GRAPH}/joins`] = { status: 200, body: { build: BUILD, joins: [] } };
    open(<GraphPicture />);
    expect(await screen.findByText(/more than the 120 drawn at once/)).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /Tables and the joins/ })).not.toBeInTheDocument();
  });

  it("says when there is no graph yet", async () => {
    const none = { status: 409, body: { error: { code: "no_graph", message: "No graph." } } };
    answers[`${GRAPH}/tables`] = none;
    answers[`${GRAPH}/joins`] = none;
    open(<GraphPicture />);
    expect(await screen.findByText("No graph yet")).toBeInTheDocument();
  });

  it("is reached from the graph's tables", async () => {
    open(<GraphTables />);
    expect(await screen.findByRole("link", { name: "Picture" })).toHaveAttribute("href", `${PAGES}/picture`);
  });
});
