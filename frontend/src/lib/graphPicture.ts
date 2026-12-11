// The picture of a connection's graph (slice R9): which boxes and arrows to
// draw, how each arrow is drawn, and where everything goes. Whether a join is
// used for tasks is the API's `usable`, decided once in the engine; nothing
// here decides it again.

import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY } from "d3-force";
import type { GraphJoin, GraphTables } from "@/api/client";
import { joinUse, percent } from "@/lib/graph";

export type TableSummary = GraphTables["tables"][number];

/**
 * How a join is drawn. `waiting` is a person's decision the graph does not
 * have yet; `unused` is a join not used for tasks (weak evidence, or blocked).
 */
export type Line = "waiting" | "trusted" | "found" | "unused" | "rejected";

/** The most trusted join between two tables decides how their one arrow is drawn; a decision waiting outranks all, so that it is seen. */
const RANK: Record<Line, number> = { waiting: 5, trusted: 4, found: 3, unused: 2, rejected: 1 };

/** Drawn unless a member asks for every join. */
const SHOWN_FIRST: ReadonlySet<Line> = new Set<Line>(["waiting", "trusted", "found"]);

/**
 * Past this many tables, the whole graph is not drawn: the page asks for one
 * table and draws it with its neighbours. A guess at where a whole picture
 * stops being worth reading, not a measurement; the development warehouse's
 * 97 tables are drawn whole, dense but readable.
 */
export const MOST_TABLES_DRAWN = 120;

/**
 * Until a member says otherwise, arrows are named when this many or fewer are
 * drawn. A guess: the shop's 12 arrows read easily with names, the development
 * warehouse's 22 are crowded in places. Not a measurement.
 */
export const NAMED_UP_TO = 30;

/** A name on an arrow longer than this is cut; the arrow's title has it whole. */
const LONGEST_NAME = 40;

export function lineOf(join: GraphJoin): Line {
  if (join.waiting) return "waiting";
  if (join.status === "rejected") return "rejected";
  if (!join.usable) return "unused";
  if (join.origin === "declared" || join.status === "confirmed") return "trusted";
  return "found";
}

export type Box = {
  name: string;
  isView: boolean;
  rows: number | null;
  /** Each join of the table to itself, in words; drawn as a note on the box, not as an arrow. */
  toItself: string[];
};

export type Arrow = {
  key: string;
  from: string;
  to: string;
  line: Line;
  /** Every pair of columns it stands for, with whether each is used, in the joins page's words. */
  pairs: string[];
  /** What is written on it: the columns of the join it is drawn as, and how many more pairs it stands for. */
  name: string;
};

export type Picture = {
  boxes: Box[];
  arrows: Arrow[];
  /** Joins left out because only those used for tasks were asked for. */
  leftOut: number;
};

/**
 * The columns of a join, once when both sides share a name, with the build's
 * confidence when the build found it and measured it. A declared join, or one
 * a person added, has no confidence: nothing was measured, and none is shown.
 */
export function joinName(join: GraphJoin): string {
  const columns = join.from_column === join.to_column ? join.from_column : `${join.from_column} → ${join.to_column}`;
  const measured = join.origin === "inferred" && join.confidence !== null && join.confidence !== undefined;
  return measured ? `${columns} · ${percent(join.confidence as number)}` : columns;
}

/** An arrow's name: its join's, with a count of the further pairs it stands for, cut when too long. */
export function arrowName(join: GraphJoin, pairs: number): string {
  const more = pairs > 1 ? ` +${pairs - 1}` : "";
  const name = joinName(join);
  const room = LONGEST_NAME - more.length;
  return (name.length > room ? `${name.slice(0, room - 1)}…` : name) + more;
}

function pair(join: GraphJoin): string {
  return `${join.from_table}.${join.from_column} to ${join.to_table}.${join.to_column}: ${joinUse(join)}`;
}

const byName = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/**
 * What to draw. `every` adds the joins not used for tasks; `focus` keeps one
 * table, those it is joined to by what is drawn, and only its own arrows: the
 * joins among its neighbours would crowd out what was asked for. Everything comes out in
 * order of name, whatever order the API listed it in.
 */
export function picture(
  tables: TableSummary[],
  joins: GraphJoin[],
  { every = false, focus = "" }: { every?: boolean; focus?: string } = {},
): Picture {
  const known = new Map(tables.map((t) => [t.name, t]));
  const drawn = joins.filter((j) => every || SHOWN_FIRST.has(lineOf(j)));
  const toItself = new Map<string, string[]>();
  const arrows = new Map<string, Omit<Arrow, "name"> & { rank: number; drawnAs: GraphJoin }>();

  for (const join of [...drawn].sort((a, b) => byName(pair(a), pair(b)))) {
    // A join to a table the graph does not list cannot be drawn; the joins page still lists it.
    if (!known.has(join.from_table) || !known.has(join.to_table)) continue;
    if (join.from_table === join.to_table) {
      toItself.set(join.from_table, [...(toItself.get(join.from_table) ?? []), pair(join)]);
      continue;
    }
    const ends = [join.from_table, join.to_table].sort(byName);
    const key = ends.join("\u0000");
    const line = lineOf(join);
    const had = arrows.get(key);
    if (!had) {
      arrows.set(key, { key, from: join.from_table, to: join.to_table, line, pairs: [pair(join)], rank: RANK[line], drawnAs: join });
    } else {
      had.pairs.push(pair(join));
      if (RANK[line] > had.rank) Object.assign(had, { from: join.from_table, to: join.to_table, line, rank: RANK[line], drawnAs: join });
    }
  }

  let kept = [...arrows.values()].sort((a, b) => byName(a.key, b.key));
  let names = [...known.keys()].sort(byName);
  if (focus && known.has(focus)) {
    const near = new Set([focus]);
    for (const a of kept) {
      if (a.from === focus) near.add(a.to);
      if (a.to === focus) near.add(a.from);
    }
    names = names.filter((n) => near.has(n));
    kept = kept.filter((a) => a.from === focus || a.to === focus);
  }

  return {
    boxes: names.map((name) => {
      const t = known.get(name) as TableSummary;
      return { name, isView: t.is_view, rows: t.rows ?? null, toItself: toItself.get(name) ?? [] };
    }),
    arrows: kept.map(({ key, from, to, line, pairs, drawnAs }) => ({ key, from, to, line, pairs, name: arrowName(drawnAs, pairs.length) })),
    leftOut: joins.length - drawn.length,
  };
}

export type PlacedBox = Box & { x: number; y: number; width: number; height: number };
export type PlacedArrow = Arrow & { x1: number; y1: number; x2: number; y2: number };
export type Placed = { boxes: PlacedBox[]; arrows: PlacedArrow[]; width: number; height: number };

/** Sizes in the picture's own units; the SVG is scaled to the page. */
const BOX_HEIGHT = 46;
const CHAR_WIDTH = 7.2;
const BOX_PADDING = 28;
const MARGIN = 24;
/** How far apart the centres of two joined boxes are pulled, at the least. */
const ARROW_LENGTH = 180;
/** Room left beside an arrow's name, so that the name does not touch the boxes at its ends. */
const NAME_ROOM = 40;
/** How long the simulation runs before anything is drawn. d3-force's own default cools in about 300 steps. */
const STEPS = 300;

function boxWidth(box: Box): number {
  const longest = Math.max(box.name.length, rowsText(box.rows).length);
  return Math.round(longest * CHAR_WIDTH + BOX_PADDING);
}

export function rowsText(rows: number | null): string {
  if (rows === null) return "rows unknown";
  return `${rows.toLocaleString("en")} ${rows === 1 ? "row" : "rows"}`;
}

/** Where a line from a box's centre towards (tx, ty) leaves the box. */
function edge(box: PlacedBox, tx: number, ty: number): [number, number] {
  const dx = tx - box.x;
  const dy = ty - box.y;
  if (dx === 0 && dy === 0) return [box.x, box.y];
  const scale = Math.min(dx === 0 ? Infinity : box.width / 2 / Math.abs(dx), dy === 0 ? Infinity : box.height / 2 / Math.abs(dy));
  return [box.x + dx * scale, box.y + dy * scale];
}

/**
 * Where each box and arrow goes. The simulation is run to the end before
 * anything is drawn, starts every box from a fixed place and uses d3-force's
 * own seeded random source: the same boxes and arrows always give the same picture.
 */
export function layout(boxes: Box[], arrows: Arrow[]): Placed {
  if (boxes.length === 0) return { boxes: [], arrows: [], width: 0, height: 0 };
  type Node = { id: string; half: number; x?: number; y?: number };
  type Link = { source: string; target: string; length: number };
  const nodes: Node[] = boxes.map((b) => ({ id: b.name, half: boxWidth(b) / 2 }));
  const half = new Map(nodes.map((n) => [n.id, n.half]));
  // An arrow is made long enough for its name between its two boxes. The name
  // is part of the graph, not of whether names are shown, so the picture is
  // still the same with names or without.
  const links: Link[] = arrows.map((a) => ({
    source: a.from,
    target: a.to,
    length: Math.max(ARROW_LENGTH, (half.get(a.from) ?? 0) + (half.get(a.to) ?? 0) + a.name.length * NAME_CHAR_WIDTH + NAME_ROOM),
  }));
  const simulation = forceSimulation<Node>(nodes)
    .force("link", forceLink<Node, Link>(links).id((n) => n.id).distance((l) => l.length))
    .force("charge", forceManyBody<Node>().strength(-600))
    .force("collide", forceCollide<Node>((n) => n.half + 14))
    // Pulled gently to the middle, so that tables joined to nothing stay near the rest.
    .force("x", forceX<Node>(0).strength(0.04))
    .force("y", forceY<Node>(0).strength(0.07))
    .stop();
  for (let i = 0; i < STEPS; i++) simulation.tick();

  const sized = boxes.map((b, i) => ({ ...b, x: nodes[i]?.x ?? 0, y: nodes[i]?.y ?? 0, width: boxWidth(b), height: BOX_HEIGHT }));
  const left = Math.min(...sized.map((b) => b.x - b.width / 2)) - MARGIN;
  const top = Math.min(...sized.map((b) => b.y - b.height / 2)) - MARGIN;
  const right = Math.max(...sized.map((b) => b.x + b.width / 2)) + MARGIN;
  const bottom = Math.max(...sized.map((b) => b.y + b.height / 2)) + MARGIN;
  const placed = sized.map((b) => ({ ...b, x: round(b.x - left), y: round(b.y - top) }));
  const at = new Map(placed.map((b) => [b.name, b]));

  return {
    boxes: placed,
    arrows: arrows.map((a) => {
      const from = at.get(a.from) as PlacedBox;
      const to = at.get(a.to) as PlacedBox;
      const [x1, y1] = edge(from, to.x, to.y);
      const [x2, y2] = edge(to, from.x, from.y);
      return { ...a, x1: round(x1), y1: round(y1), x2: round(x2), y2: round(y2) };
    }),
    width: round(right - left),
    height: round(bottom - top),
  };
}

function round(n: number): number {
  return Math.round(n * 10) / 10;
}

/** A name's size in the picture's units, for keeping names off boxes and off each other; the font is 11.5px. */
const NAME_CHAR_WIDTH = 6.4;
const NAME_HEIGHT = 15;
/**
 * Where along its arrow a name may go, as a share of the arrow's length from
 * where it starts: the middle first, then either side. The first place that
 * covers no box and no name already placed is taken; if none is free, the name
 * is not written, and the arrow's title still gives it.
 */
const NAME_PLACES = [0.5, 0.38, 0.62, 0.28, 0.72, 0.2, 0.8];

type Rect = { left: number; top: number; right: number; bottom: number };

function overlaps(a: Rect, b: Rect): boolean {
  return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
}

/**
 * Where each arrow's name is written; an arrow with no room for its name is
 * left out. It moves only names, never a box, so the picture is the same with
 * names or without; and it takes the arrows in their order, so the same
 * picture always gets the same places.
 */
export function namePlaces(placed: Placed): Map<string, { x: number; y: number }> {
  const taken: Rect[] = placed.boxes.map((b) => ({
    left: b.x - b.width / 2,
    top: b.y - b.height / 2,
    right: b.x + b.width / 2,
    bottom: b.y + b.height / 2,
  }));
  const places = new Map<string, { x: number; y: number }>();
  for (const a of placed.arrows) {
    const half = (a.name.length * NAME_CHAR_WIDTH) / 2;
    const at = (share: number) => {
      const x = a.x1 + (a.x2 - a.x1) * share;
      const y = a.y1 + (a.y2 - a.y1) * share;
      return { x, y, rect: { left: x - half, top: y - NAME_HEIGHT / 2, right: x + half, bottom: y + NAME_HEIGHT / 2 } };
    };
    const free = NAME_PLACES.map(at).find((p) => !taken.some((r) => overlaps(p.rect, r)));
    if (!free) continue;
    taken.push(free.rect);
    places.set(a.key, { x: round(free.x), y: round(free.y) });
  }
  return places;
}
