"use client";

// The workspace's connections, each with how its latest test stands. Asked
// about again while any test is under way.

import { Empty } from "@/components/Empty";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type Connection } from "@/api/client";
import { TestState } from "@/components/connections/TestState";
import { useSession } from "@/components/session";
import { ago, buildUnderWay, tablesAndViews, testState, typeLabel } from "@/lib/connections";
import { usePolled } from "@/lib/usePolled";

export default function Connections() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const { state } = usePolled(
    workspaceId,
    () => api.connections(workspaceId),
    (found: Connection[]) =>
      found.some((c) => testState(c.latest_test) === "testing" || buildUnderWay(c.latest_build)),
  );
  const base = `/w/${workspaceId}/connections`;

  return (
    <main className="content">
      <div className="heading">
        <h1>Connections</h1>
        {canChange ? (
          <Link href={`${base}/new`} className="primary">
            Add connection
          </Link>
        ) : null}
      </div>
      <p className="lead">The databases this workspace reads. Nothing is ever written to them.</p>
      {state.status === "loading" ? <p className="pending">Loading</p> : null}
      {state.status === "failed" ? (
        <p role="alert" className="problem spaced">
          {state.message}
        </p>
      ) : null}
      {state.status === "ready" && state.value.length === 0 ? (
        <Empty action={canChange ? { href: `/w/${workspaceId}/connections/new`, label: "Add a connection" } : undefined}>
          No database is connected yet.{" "}
          {canChange
            ? "Add one with its address and an account that can only read."
            : "An editor or an owner of this workspace can add one."}
        </Empty>
      ) : null}
      {state.status === "ready" && state.value.length > 0 ? (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Type</th>
              <th scope="col">Database</th>
              <th scope="col">Latest test</th>
              <th scope="col">Graph</th>
            </tr>
          </thead>
          <tbody>
            {state.value.map((c) => (
              <tr key={c.id}>
                <th scope="row">
                  <Link href={`${base}/${c.id}`} className="link">
                    {c.name}
                  </Link>
                </th>
                <td>{typeLabel(c.type)}</td>
                <td>
                  {c.database}
                  <span className="muted small cell-sub">
                    {c.host}:{c.port}
                  </span>
                </td>
                <td>
                  <TestState test={c.latest_test} />
                  {c.latest_test?.can_write ? <span className="mark">Can write</span> : null}
                  {c.latest_test ? (
                    <span className="muted small cell-sub">
                      {ago(c.latest_test.finished_at ?? c.latest_test.requested_at)}
                    </span>
                  ) : null}
                </td>
                <td>
                  {buildUnderWay(c.latest_build) ? (
                    <span className="state state-testing">Building</span>
                  ) : c.graph ? (
                    <>
                      {tablesAndViews(c.graph.scope_tables)}
                      <span className="muted small cell-sub">
                        Built {ago(c.graph.finished_at ?? c.graph.requested_at)}
                      </span>
                    </>
                  ) : (
                    <span className="muted">None</span>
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
