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
import { arrowName, joinName, layout, lineOf, MOST_TABLES_DRAWN, NAMED_UP_TO, namePlaces, picture, type TableSummary } from "@/lib/graphPicture";

const router = { replace: vi.fn(), push: vi.fn() };

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => ({ workspaceId: "w-1", connectionId: "c-1" }),
  useSearchParams: () => new URLSearchParams(""),
  useSelectedLayoutSegments: () => ["connections", "c-1", "graph", "picture"],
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

  it("keeps a focused table, the tables it joins and its own arrows, and nothing else", () => {
    const shown = picture(TABLES, [FOUND, DECLARED, CONFIRMED], { focus: "orders" });
    expect(shown.boxes.map((b) => b.name)).toEqual(["customers", "orders", "stores"]);
    expect(shown.arrows).toHaveLength(2);
    const between = { ...DECLARED, from_table: "customers", from_column: "home_store", to_table: "stores" };
    const focused = picture(TABLES, [FOUND, DECLARED, between], { focus: "orders" });
    expect(focused.boxes).toHaveLength(3);
    expect(focused.arrows.map((a) => a.key)).toEqual(["customers\u0000orders", "orders\u0000stores"]);
  });

  it("leaves out a join to a table the graph does not list", () => {
    const shown = picture(TABLES, [{ ...FOUND, to_table: "gone" }]);
    expect(shown.arrows).toHaveLength(0);
  });
});

describe("an arrow's name", () => {
  it("names a shared column once and two different columns in the arrow's direction", () => {
    expect(joinName(DECLARED)).toBe("store_id");
    expect(joinName({ ...DECLARED, to_column: "id" })).toBe("store_id → id");
  });

  it("gives the confidence only for a join the build found, and only when it was measured", () => {
    expect(joinName(FOUND)).toBe("customer_id · 100%");
    expect(joinName(WEAK)).toBe("region · 53%");
    expect(joinName({ ...FOUND, confidence: null })).toBe("customer_id");
    expect(joinName({ ...FOUND, origin: "recorded", evidence: "person", confidence: null })).toBe("customer_id");
    expect(joinName({ ...FOUND, origin: "declared", confidence: 0.9 })).toBe("customer_id");
  });

  it("counts the further pairs it stands for, and cuts a long name keeping the count", () => {
    expect(arrowName(DECLARED, 3)).toBe("store_id +2");
    const long = { ...DECLARED, from_column: "a_very_long_column_name_for_a_key", to_column: "another_long_name" };
    const name = arrowName(long, 2);
    expect(name).toHaveLength(40);
    expect(name.endsWith("… +1")).toBe(true);
  });

  it("is the name of the join the arrow is drawn as, the most trusted", () => {
    const shown = picture(TABLES, [WEAK, BLOCKED, { ...WEAK, from_column: "region_code", to_column: "region_code", confidence: 0.97, usable: true }], { every: true });
    expect(shown.arrows.find((a) => a.key === "orders\u0000regions")?.name).toBe("region_code · 97% +2");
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

  it("writes each name on its arrow, clear of the boxes and of the other names, the same every time", () => {
    const shown = picture(TABLES, [FOUND, DECLARED, CONFIRMED, WAITING]);
    const placed = layout(shown.boxes, shown.arrows);
    const places = namePlaces(placed);
    expect(namePlaces(placed)).toEqual(places);
    const rect = (x: number, y: number, w: number, h: number) => ({ left: x - w / 2, right: x + w / 2, top: y - h / 2, bottom: y + h / 2 });
    const apart = (a: ReturnType<typeof rect>, b: ReturnType<typeof rect>) => a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top;
    const names = placed.arrows.map((a) => {
      const at = places.get(a.key) as { x: number; y: number };
      const lo = Math.min(a.x1, a.x2) - 0.1;
      const hi = Math.max(a.x1, a.x2) + 0.1;
      expect(at.x).toBeGreaterThanOrEqual(lo);
      expect(at.x).toBeLessThanOrEqual(hi);
      return rect(at.x, at.y, a.name.length * 6.4, 15);
    });
    for (const [i, n] of names.entries()) {
      for (const b of placed.boxes) expect(apart(n, rect(b.x, b.y, b.width, b.height))).toBe(true);
      for (const m of names.slice(i + 1)) expect(apart(n, m)).toBe(true);
    }
  });

  it("leaves out a name that has no room, rather than write it over a box", () => {
    const box = (name: string, x: number) => ({ name, isView: false, rows: 1, toItself: [], x, y: 30, width: 80, height: 46 });
    const arrow = { key: "a\u0000b", from: "a", to: "b", line: "trusted" as const, pairs: ["a.x to b.x: Used for tasks"], name: "a_long_column_name_here", x1: 80, y1: 30, x2: 100, y2: 30 };
    expect(namePlaces({ boxes: [box("a", 40), box("b", 140)], arrows: [arrow], width: 180, height: 60 }).size).toBe(0);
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

  it("names the arrows of a small picture, and takes the names off and back when asked", async () => {
    open(<GraphPicture />);
    const choice = await screen.findByRole("checkbox", { name: "Name the columns on each arrow" });
    expect(choice).toBeChecked();
    const names = screen.getAllByTestId("arrow-name").map((n) => n.textContent);
    expect(names.sort()).toEqual(["customer_id · 100%", "region · 53%", "store_id"]);
    await userEvent.click(choice);
    expect(screen.queryAllByTestId("arrow-name")).toHaveLength(0);
    await userEvent.click(choice);
    expect(screen.getAllByTestId("arrow-name")).toHaveLength(3);
  });

  it("leaves the names off past the arrows it names by itself, until asked for them", async () => {
    const many = Array.from({ length: NAMED_UP_TO + 2 }, (_, i) => table(`t${String(i).padStart(2, "0")}`));
    const chain = many.slice(1).map((t, i) => ({ ...DECLARED, from_table: many[i]?.name ?? "", to_table: t.name }));
    answers[`${GRAPH}/tables`] = { status: 200, body: { build: BUILD, tables: many } };
    answers[`${GRAPH}/joins`] = { status: 200, body: { build: BUILD, joins: chain } };
    open(<GraphPicture />);
    const choice = await screen.findByRole("checkbox", { name: "Name the columns on each arrow" });
    expect(screen.getAllByTestId("arrow")).toHaveLength(NAMED_UP_TO + 1);
    expect(choice).not.toBeChecked();
    expect(screen.queryAllByTestId("arrow-name")).toHaveLength(0);
    await userEvent.click(choice);
    const written = screen.getAllByTestId("arrow-name").length;
    const crowded = Number(/(\d+) arrows? (?:is|are) too crowded/.exec(document.body.textContent ?? "")?.[1] ?? 0);
    expect(written).toBeGreaterThan(0);
    expect(written + crowded).toBe(NAMED_UP_TO + 1);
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
