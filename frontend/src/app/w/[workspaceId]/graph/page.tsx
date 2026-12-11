"use client";

// The Graph section of the frame: each connection of the workspace with its
// graph, or the way to build one. A graph belongs to a connection.

import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type Connection } from "@/api/client";
import { ago, buildUnderWay, tablesAndViews } from "@/lib/connections";
import { usePolled } from "@/lib/usePolled";

export default function Graphs() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { state } = usePolled(
    workspaceId,
    () => api.connections(workspaceId),
    (found: Connection[]) => found.some((c) => buildUnderWay(c.latest_build)),
  );
  const connections = `/w/${workspaceId}/connections`;

  return (
    <main className="content">
      <h1>Graph</h1>
      <p className="lead">
        A database&apos;s tables, columns, stored values and joins, with the evidence for each join. Each
        connection has a graph of its own.
      </p>
      {state.status === "loading" ? <p className="pending">Loading</p> : null}
      {state.status === "failed" ? (
        <p role="alert" className="problem spaced">
          {state.message}
        </p>
      ) : null}
      {state.status === "ready" && state.value.length === 0 ? (
        <p className="pending">
          There is no connection yet, so there is no graph.{" "}
          <Link className="link" href={connections}>
            Connections
          </Link>
        </p>
      ) : null}
      {state.status === "ready" && state.value.length > 0 ? (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Connection</th>
              <th scope="col">Graph</th>
            </tr>
          </thead>
          <tbody>
            {state.value.map((c) => (
              <tr key={c.id}>
                <th scope="row">
                  <Link className="link" href={`${connections}/${c.id}`}>
                    {c.name}
                  </Link>
                </th>
                <td>
                  {c.graph ? (
                    <>
                      <Link className="link" href={`${connections}/${c.id}/graph`}>
                        Open the graph
                      </Link>
                      <span className="muted small cell-sub">
                        {tablesAndViews(c.graph.scope_tables)}, built {ago(c.graph.finished_at ?? c.graph.requested_at)}
                        {buildUnderWay(c.latest_build) ? "; being built again" : ""}
                      </span>
                    </>
                  ) : buildUnderWay(c.latest_build) ? (
                    <span className="state state-testing">Building</span>
                  ) : (
                    <span className="muted">Not built yet</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </main>
  );
}
