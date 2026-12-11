"use client";

// A picture of a connection's graph (slice R9): each table a box, each join an
// arrow drawn by whether it is used for tasks. It decides nothing: joins are
// decided on the joins page, and everything drawn is listed there and on the
// tables page, which are the picture's text equivalent.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { api, type GraphJoins, type GraphTables } from "@/api/client";
import { BuildNote, GraphPage, GraphTabs, Trail, useGraphBase } from "@/components/graph/GraphPage";
import { count } from "@/lib/connections";
import { graphPath } from "@/lib/graph";
import { layout, type Line, MOST_TABLES_DRAWN, NAMED_UP_TO, namePlaces, picture, rowsText } from "@/lib/graphPicture";

type Loaded = { joins: GraphJoins; tables: GraphTables };

const KEY: { line: Line; says: string }[] = [
  { line: "trusted", says: "Declared by the database, or confirmed by a person; used for tasks" },
  { line: "found", says: "Found by the build from its evidence; used for tasks" },
  { line: "waiting", says: "Decided by a person since the build; takes effect when the graph is built again" },
  { line: "unused", says: "Not used for tasks: the evidence is too weak, or it is blocked" },
  { line: "rejected", says: "Rejected by a person; never used" },
];

function Sample({ line }: { line: Line }) {
  return (
    <svg className="picture-sample" width="40" height="10" aria-hidden="true">
      <line x1="2" y1="5" x2="38" y2="5" className={`arrow arrow-${line}`} />
    </svg>
  );
}

function Drawing({ loaded }: { loaded: Loaded }) {
  const { connection, base } = useGraphBase();
  const router = useRouter();
  const [every, setEvery] = useState(false);
  const [focus, setFocus] = useState("");
  // null until the member changes it: then names follow how many arrows are drawn.
  const [naming, setNaming] = useState<boolean | null>(null);
  const { build } = loaded.joins;
  const tables = loaded.tables.tables;
  const names = useMemo(() => tables.map((t) => t.name).sort(), [tables]);

  const drawn = useMemo(() => picture(tables, loaded.joins.joins, { every, focus }), [tables, loaded.joins.joins, every, focus]);
  const tooMany = drawn.boxes.length > MOST_TABLES_DRAWN;
  const named = naming ?? (drawn.arrows.length <= NAMED_UP_TO || Boolean(focus));
  const placed = useMemo(() => (tooMany ? null : layout(drawn.boxes, drawn.arrows)), [drawn, tooMany]);
  const places = useMemo(() => (placed && named ? namePlaces(placed) : new Map<string, { x: number; y: number }>()), [placed, named]);
  const unnamed = placed && named ? placed.arrows.length - places.size : 0;

  const open = (name: string) => router.push(graphPath(base, "table", { name }));

  return (
    <main className="content wide">
      <Trail
        steps={[
          { label: "Connection", href: connection },
          { label: "Graph", href: base },
        ]}
      />
      <h1>Picture of the graph</h1>
      <GraphTabs current="picture" />
      <p className="lead">
        Each table is a box and each join an arrow, drawn by whether it is used to make tasks. Open a box for its
        table; the evidence for each join, and the decisions on it, are on{" "}
        <Link className="link" href={graphPath(base, "joins")}>
          the joins page
        </Link>
        .
      </p>
      <BuildNote build={build} />

      <div className="toolbar">
        <label className="field toolbar-filter">
          <span className="field-label">Tables shown</span>
          <select value={focus} onChange={(event) => setFocus(event.target.value)}>
            <option value="">Every table</option>
            {names.map((name) => (
              <option key={name} value={name}>
                {name} and the tables it joins
              </option>
            ))}
          </select>
        </label>
        <label className="check">
          <input type="checkbox" checked={every} onChange={(event) => setEvery(event.target.checked)} />
          Also show joins not used for tasks
        </label>
        <label className="check">
          <input type="checkbox" checked={named} onChange={(event) => setNaming(event.target.checked)} />
          Name the columns on each arrow
        </label>
      </div>

      <p className="muted small">
        {count(drawn.boxes.length)} {drawn.boxes.length === 1 ? "table" : "tables"} and {count(drawn.arrows.length)}{" "}
        {drawn.arrows.length === 1 ? "arrow" : "arrows"} drawn.
        {drawn.leftOut > 0 ? ` ${count(drawn.leftOut)} ${drawn.leftOut === 1 ? "join is" : "joins are"} not used for tasks and not shown.` : ""}
        {unnamed > 0
          ? ` ${count(unnamed)} ${unnamed === 1 ? "arrow is" : "arrows are"} too crowded to name; point at one for its columns${focus ? "" : ", or choose a table"}.`
          : ""}
      </p>

      {tooMany ? (
        <p className="warning spaced" role="note">
          This graph has {count(drawn.boxes.length)} tables, more than the {MOST_TABLES_DRAWN} drawn at once. Choose a
          table above to see it with the tables it joins.
        </p>
      ) : placed && placed.boxes.length > 0 ? (
        <div className="picture-frame">
          <svg
            className="graph-picture"
            viewBox={`0 0 ${placed.width} ${placed.height}`}
            style={{ maxWidth: placed.width }}
            role="group"
            aria-label={`Tables and the joins between them: ${count(placed.boxes.length)} tables, ${count(placed.arrows.length)} arrows`}
          >
            <defs>
              {KEY.map(({ line }) => (
                <marker
                  key={line}
                  id={`head-${line}`}
                  viewBox="0 0 10 10"
                  refX="9"
                  refY="5"
                  markerWidth="7"
                  markerHeight="7"
                  orient="auto-start-reverse"
                >
                  <path d="M0,0 L10,5 L0,10 z" className={`head head-${line}`} />
                </marker>
              ))}
            </defs>
            {placed.arrows.map((a) => (
              <line
                key={a.key}
                x1={a.x1}
                y1={a.y1}
                x2={a.x2}
                y2={a.y2}
                className={`arrow arrow-${a.line}`}
                markerEnd={`url(#head-${a.line})`}
                data-testid="arrow"
                data-line={a.line}
              >
                <title>{a.pairs.join("\n")}</title>
              </line>
            ))}
            {placed.boxes.map((b) => (
              <g
                key={b.name}
                className={`box${b.isView ? " box-view" : ""}${b.name === focus ? " box-focus" : ""}`}
                transform={`translate(${b.x - b.width / 2} ${b.y - b.height / 2})`}
                role="link"
                tabIndex={0}
                aria-label={`${b.name}${b.isView ? ", a view" : ""}, ${rowsText(b.rows)}`}
                onClick={() => open(b.name)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    open(b.name);
                  }
                }}
              >
                <title>
                  {[`${b.name}${b.isView ? " (view)" : ""}, ${rowsText(b.rows)}`, ...b.toItself.map((p) => `Joined to itself: ${p}`)].join("\n")}
                </title>
                <rect width={b.width} height={b.height} rx="6" />
                <text x={b.width / 2} y="19" className="box-name">
                  {b.name}
                </text>
                <text x={b.width / 2} y="35" className="box-rows">
                  {rowsText(b.rows)}
                  {b.toItself.length > 0 ? " ↺" : ""}
                </text>
              </g>
            ))}
            {named
              ? placed.arrows.map((a) => {
                  const at = places.get(a.key);
                  return at ? (
                  <text
                    key={a.key}
                    x={at.x}
                    y={at.y}
                    dy="0.35em"
                    className={`arrow-name arrow-name-${a.line}`}
                    data-testid="arrow-name"
                    aria-hidden="true"
                  >
                    {a.name}
                  </text>
                  ) : null;
                })
              : null}
          </svg>
        </div>
      ) : (
        <p className="muted spaced">There are no tables to draw.</p>
      )}

      <h2 className="spaced">Key</h2>
      <ul className="picture-key">
        {KEY.map(({ line, says }) => (
          <li key={line}>
            <Sample line={line} /> {says}
          </li>
        ))}
        <li>
          <svg className="picture-sample" width="40" height="14" aria-hidden="true">
            <rect x="4" y="1" width="32" height="12" rx="3" className="box-view-sample" />
          </svg>{" "}
          A view; ↺ a table joined to itself
        </li>
      </ul>
    </main>
  );
}

export default function GraphPicture() {
  const { workspaceId, connectionId } = useGraphBase();
  return (
    <GraphPage
      ask={`picture ${connectionId}`}
      load={async () => {
        const [joins, tables] = await Promise.all([
          api.graphJoins(workspaceId, connectionId),
          api.graphTables(workspaceId, connectionId),
        ]);
        return { joins, tables };
      }}
      what="That"
    >
      {(loaded) => <Drawing loaded={loaded} />}
    </GraphPage>
  );
}
