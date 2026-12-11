"use client";

// Where a value is stored: every column that holds exactly what was typed,
// whatever its case, and then other values that hold a word of it.

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { api, type ValueHome } from "@/api/client";
import { BuildNote, GraphPage, GraphTabs, Trail, useGraphBase } from "@/components/graph/GraphPage";
import { count } from "@/lib/connections";
import { graphPath } from "@/lib/graph";

function Homes({ homes, base }: { homes: ValueHome[]; base: string }) {
  return (
    <table className="table">
      <thead>
        <tr>
          <th scope="col">Column</th>
          <th scope="col">Stored as</th>
          <th scope="col" className="number">
            Rows
          </th>
        </tr>
      </thead>
      <tbody>
        {homes.map((h) => (
          <tr key={`${h.table}\u001f${h.column}`}>
            <th scope="row">
              <Link className="link" href={graphPath(base, "table", { name: h.table })}>
                {h.table}
              </Link>
              <span className="cell-sub">{h.column}</span>
            </th>
            <td>{h.stored}</td>
            <td className="number">{count(h.rows)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function SearchPage() {
  const { workspaceId, connectionId, connection, base } = useGraphBase();
  const router = useRouter();
  const q = useSearchParams().get("q") ?? "";
  const [typed, setTyped] = useState(q);

  return (
    <main className="content">
      <Trail
        steps={[
          { label: "Connection", href: connection },
          { label: "Graph", href: base },
        ]}
      />
      <h1>Find a value</h1>
      <GraphTabs current="search" />
      <form
        className="toolbar"
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          if (typed.trim()) router.push(graphPath(base, "search", { q: typed.trim() }));
        }}
      >
        <label className="field toolbar-filter">
          <span className="field-label">A value, as it might be stored</span>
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
      </form>
      {q ? (
        <GraphPage ask={`search ${connectionId} ${q}`} load={() => api.graphSearch(workspaceId, connectionId, q)} what="That">
          {({ build, result }) => (
            <>
              <div className="spaced">
                <BuildNote build={build} />
              </div>
              <h2>
                {result.exact.length === 0
                  ? "No column holds exactly that"
                  : `${count(result.exact.length)} ${result.exact.length === 1 ? "column holds" : "columns hold"} exactly that`}
              </h2>
              {result.exact.length > 0 ? (
                <Homes homes={result.exact} base={base} />
              ) : (
                <p>
                  Only indexed columns are searched: categories and names. Identifiers, free text and columns
                  marked as personal data have no values in the graph.
                </p>
              )}
              {result.similar.length > 0 ? (
                <>
                  <h2>Other values that hold a word of it</h2>
                  <ul className="plain">
                    {result.similar.map((hit) => (
                      <li key={hit.value}>
                        <Link className="link" href={graphPath(base, "search", { q: hit.homes[0]?.stored ?? hit.value })}>
                          {hit.homes[0]?.stored ?? hit.value}
                        </Link>
                        <span className="muted small">
                          {" "}
                          in {count(hit.homes.length)} {hit.homes.length === 1 ? "column" : "columns"}
                        </span>
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
            </>
          )}
        </GraphPage>
      ) : (
        <p className="pending">Type a value to see every column that holds it.</p>
      )}
    </main>
  );
}

export default function Page() {
  return (
    <Suspense>
      <SearchPage />
    </Suspense>
  );
}
