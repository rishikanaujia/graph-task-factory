"use client";

// The Graph section of the frame: each connection of the workspace with its
// graph, and, for an owner or an editor, the way to build it. A build starts
// from the connection's scope page, which saves the tables chosen and builds.

import { Empty } from "@/components/Empty";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type Connection } from "@/api/client";
import { useSession } from "@/components/session";
import { ago, buildUnderWay, tablesAndViews } from "@/lib/connections";
import { usePolled } from "@/lib/usePolled";

export default function Graphs() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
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
        <Empty action={{ href: connections, label: "Go to connections" }}>
          There is no connection yet, so there is no graph.
        </Empty>
      ) : null}
      {state.status === "ready" && state.value.length > 0 ? (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Connection</th>
              <th scope="col">Graph</th>
              {canChange ? (
                <th scope="col">
                  <span className="visually-hidden">Build</span>
                </th>
              ) : null}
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
                {canChange ? (
                  <td className="number">
                    {buildUnderWay(c.latest_build) ? (
                      <button type="button" className="secondary small" disabled>
                        {c.graph ? "Build again" : "Build graph"}
                      </button>
                    ) : (
                      <Link
                        className={c.graph ? "secondary small" : "primary small"}
                        href={`${connections}/${c.id}/scope`}
                        aria-label={`${c.graph ? "Build again" : "Build graph"}: ${c.name}`}
                      >
                        {c.graph ? "Build again" : "Build graph"}
                      </Link>
                    )}
                  </td>
                ) : null}
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </main>
  );
}
