"use client";

// A connection's runs: the way to start one, and the ones there have been.
// It reads them itself, and again while one is under way.

import Link from "next/link";
import { api, type Run } from "@/api/client";
import { RunsTable } from "@/components/runs/RunsTable";
import { runUnderWay } from "@/lib/runs";
import { usePolled } from "@/lib/usePolled";

type Props = { workspaceId: string; connectionId: string; hasGraph: boolean; canChange: boolean };

export function RunsPanel({ workspaceId, connectionId, hasGraph, canChange }: Props) {
  const { state } = usePolled(
    `${workspaceId}/${connectionId}/runs`,
    () => api.runs(workspaceId, connectionId),
    (found: Run[]) => found.some(runUnderWay),
  );
  const start = `/w/${workspaceId}/connections/${connectionId}/runs/new`;

  return (
    <>
      <div className="heading">
        <h2>Runs</h2>
        {hasGraph ? (
          <Link href={start} className="secondary">
            {canChange ? "Start a run" : "See what a run would send"}
          </Link>
        ) : null}
      </div>
      {state.status === "failed" ? (
        <p role="alert" className="problem">
          {state.message}
        </p>
      ) : null}
      {state.status === "ready" && state.value.length > 0 ? (
        <>
          <RunsTable workspaceId={workspaceId} runs={state.value} />
          <p className="small">
            <Link className="link" href={`/w/${workspaceId}/tasks`}>
              Tasks
            </Link>{" "}
            has the tasks these runs accepted, for review and download.
          </p>
        </>
      ) : null}
      {state.status === "ready" && state.value.length === 0 ? (
        <p className="pending">
          {hasGraph
            ? "No run yet. A run draws task outlines from the graph, has models word them and write their SQL, and keeps only the tasks that pass every check against the database."
            : "Tasks are generated from a graph. Build this connection's graph first."}
        </p>
      ) : null}
    </>
  );
}
