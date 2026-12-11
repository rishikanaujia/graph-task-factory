"use client";

// The stored values of one column, most frequent first, a page at a time.
// These are values copied from the customer's database, shown as text.

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { api } from "@/api/client";
import { BuildNote, GraphPage, GraphTabs, Trail, useGraphBase } from "@/components/graph/GraphPage";
import { count } from "@/lib/connections";
import { graphPath } from "@/lib/graph";

// How many values a page shows: what the API gives when no limit is asked for.
const PAGE = 100;

function ValuesPage() {
  const { workspaceId, connectionId, connection, base } = useGraphBase();
  const params = useSearchParams();
  const table = params.get("table") ?? "";
  const column = params.get("column") ?? "";
  const offset = Math.max(0, Number.parseInt(params.get("offset") ?? "0", 10) || 0);

  return (
    <GraphPage
      ask={`values ${connectionId} ${table} ${column} ${offset}`}
      load={() => api.graphValues(workspaceId, connectionId, table, column, offset)}
      what={table && column ? `The column ${table}.${column}` : "That column"}
    >
      {({ build, page }) => {
        const last = page.offset + page.values.length;
        const at = (to: number) => graphPath(base, "values", { table: page.table, column: page.column, offset: String(to) });
        return (
          <main className="content">
            <Trail
              steps={[
                { label: "Connection", href: connection },
                { label: "Graph", href: base },
                { label: page.table, href: graphPath(base, "table", { name: page.table }) },
              ]}
            />
            <h1>
              {page.table}.{page.column}
            </h1>
            <GraphTabs current="tables" />
            <p className="lead">
              {page.total === 0
                ? "No value of this column is in the graph."
                : `Values ${count(page.offset + 1)} to ${count(last)} of the ${count(page.total)} in the graph, most frequent first, as they are stored.`}
            </p>
            <BuildNote build={build} />
            {page.values.length > 0 ? (
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Value</th>
                    <th scope="col" className="number">
                      Rows holding it
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {page.values.map((v) => (
                    <tr key={v.value}>
                      <th scope="row">
                        <Link className="link" href={graphPath(base, "search", { q: v.value })}>
                          {v.value}
                        </Link>
                      </th>
                      <td className="number">{count(v.rows)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
            <div className="actions spaced">
              {page.offset > 0 ? (
                <Link className="secondary" href={at(Math.max(0, page.offset - PAGE))}>
                  Earlier values
                </Link>
              ) : null}
              {last < page.total ? (
                <Link className="secondary" href={at(last)}>
                  More values
                </Link>
              ) : null}
            </div>
          </main>
        );
      }}
    </GraphPage>
  );
}

export default function Page() {
  return (
    <Suspense>
      <ValuesPage />
    </Suspense>
  );
}
