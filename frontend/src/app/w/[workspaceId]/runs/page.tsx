"use client";

// The Runs section of the frame: every run of the workspace, newest first, and
// for each connection with a graph the way to start one. A run belongs to a
// connection.

import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type Connection, type Run } from "@/api/client";
import { RunsTable } from "@/components/runs/RunsTable";
import { useSession } from "@/components/session";
import { runUnderWay } from "@/lib/runs";
import { usePolled } from "@/lib/usePolled";

type Loaded = { runs: Run[]; connections: Connection[] };

export default function Runs() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const { state } = usePolled<Loaded>(
    workspaceId,
    async () => {
      const [runs, connections] = await Promise.all([api.workspaceRuns(workspaceId), api.connections(workspaceId)]);
      return { runs, connections };
    },
    (loaded) => loaded.runs.some(runUnderWay),
  );
  const connections = `/w/${workspaceId}/connections`;

  return (
    <main className="content wide">
      <h1>Runs</h1>
      <p className="lead">
        A run generates tasks from a connection&apos;s graph: it draws outlines, has models word them and write
        their SQL, and keeps only the tasks that pass every check against the database.
      </p>
      {state.status === "loading" ? <p className="pending">Loading</p> : null}
      {state.status === "failed" ? (
        <p role="alert" className="problem spaced">
          {state.message}
        </p>
      ) : null}
      {state.status === "ready" ? (
        <>
          <h2>Start a run</h2>
          {state.value.connections.length === 0 ? (
            <p className="pending">
              There is no connection yet, so there is nothing to generate tasks from.{" "}
              <Link className="link" href={connections}>
                Connections
              </Link>
            </p>
          ) : (
            <ul className="plain run-starts">
              {state.value.connections.map((c) => (
                <li key={c.id}>
                  <Link className="link" href={`${connections}/${c.id}`}>
                    {c.name}
                  </Link>
                  {c.graph ? (
                    <Link className="secondary" href={`${connections}/${c.id}/runs/new`}>
                      {canChange ? "Start a run" : "See what a run would send"}
                    </Link>
                  ) : (
                    <span className="muted">No graph yet: build its graph first</span>
                  )}
                </li>
              ))}
            </ul>
          )}
          <h2>Runs so far</h2>
          {state.value.runs.length === 0 ? (
            <p className="pending">No run has been started in this workspace.</p>
          ) : (
            <RunsTable workspaceId={workspaceId} runs={state.value.runs} withConnection />
          )}
        </>
      ) : null}
    </main>
  );
}
