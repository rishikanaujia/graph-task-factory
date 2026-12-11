"use client";

// A connection's graph: its tables and views, with what the graph holds of
// each, a box to find a value in any column, and the way to its joins.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/api/client";
import { BuildNote, GraphPage, Trail, useGraphBase } from "@/components/graph/GraphPage";
import { count } from "@/lib/connections";
import { graphPath } from "@/lib/graph";

export default function GraphTables() {
  const { workspaceId, connectionId, connection, base } = useGraphBase();
  const router = useRouter();
  const [typed, setTyped] = useState("");

  return (
    <GraphPage ask={`tables ${connectionId}`} load={() => api.graphTables(workspaceId, connectionId)} what="That">
      {({ build, tables }) => (
        <main className="content">
          <Trail steps={[{ label: "Connection", href: connection }]} />
          <h1>Graph</h1>
          <p className="lead">
            What the product knows about this database: its tables and views, the values it has indexed, and how
            the tables join.
          </p>
          <BuildNote build={build} />

          <form
            className="toolbar"
            role="search"
            onSubmit={(event) => {
              event.preventDefault();
              if (typed.trim()) router.push(graphPath(base, "search", { q: typed.trim() }));
            }}
          >
            <label className="field toolbar-filter">
              <span className="field-label">Find a value in any column</span>
              <input
                type="search"
                autoCapitalize="none"
                spellCheck={false}
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
              />
            </label>
            <button type="submit" className="secondary">
              Find
            </button>
            <Link className="secondary" href={graphPath(base, "joins")}>
              All joins
            </Link>
            <Link className="secondary" href={graphPath(base, "picture")}>
              Picture
            </Link>
          </form>

          <table className="table">
            <thead>
              <tr>
                <th scope="col">Table or view</th>
                <th scope="col" className="number">
                  Columns
                </th>
                <th scope="col" className="number">
                  Rows
                </th>
                <th scope="col" className="number">
                  Values indexed
                </th>
                <th scope="col" className="number">
                  Joins
                </th>
              </tr>
            </thead>
            <tbody>
              {tables.map((t) => (
                <tr key={t.name}>
                  <th scope="row">
                    <Link className="link" href={graphPath(base, "table", { name: t.name })}>
                      {t.name}
                    </Link>
                    {t.is_view ? <span className="muted small"> view</span> : null}
                  </th>
                  <td className="number">{count(t.columns)}</td>
                  <td className="number">{t.rows === null || t.rows === undefined ? "unknown" : count(t.rows)}</td>
                  <td className="number">
                    {count(t.values)}
                    <span className="muted small cell-sub">
                      in {count(t.indexed_columns)} {t.indexed_columns === 1 ? "column" : "columns"}
                    </span>
                  </td>
                  <td className="number">{count(t.joins)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </main>
      )}
    </GraphPage>
  );
}
