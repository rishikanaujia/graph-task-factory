"use client";

// The Evaluations section: every evaluation of the workspace, newest first.
// An evaluation is of a frozen version of a task set, so one is started from
// a version's page.

import { Empty } from "@/components/Empty";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type Evaluation } from "@/api/client";
import { EvaluationsTable } from "@/components/evaluations/EvaluationsTable";
import { evaluationUnderWay } from "@/lib/evaluations";
import { usePolled } from "@/lib/usePolled";

export default function Evaluations() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { state } = usePolled<Evaluation[]>(
    workspaceId,
    () => api.evaluations(workspaceId),
    (found) => found.some(evaluationUnderWay),
  );

  return (
    <main className="content wide">
      <h1>Evaluations</h1>
      <p className="lead">
        An evaluation gives a frozen version of a task set to solvers. Each is given a task&apos;s question and
        nothing else of it, writes SQL, and has solved the task when that SQL returns the expected result.
      </p>
      <p className="muted">
        To start one, open a version of a task set and choose &quot;Evaluate this version&quot;.{" "}
        <Link className="link" href={`/w/${workspaceId}/tasks/sets`}>
          Task sets
        </Link>
      </p>
      {state.status === "loading" ? <p className="pending">Loading</p> : null}
      {state.status === "failed" ? (
        <p role="alert" className="problem spaced">
          {state.message}
        </p>
      ) : null}
      {state.status === "ready" && state.value.length === 0 ? (
        <Empty action={{ href: `/w/${workspaceId}/tasks/sets`, label: "Go to task sets" }}>
          No evaluation has been started in this workspace. One is started from a frozen version of a task set.
        </Empty>
      ) : null}
      {state.status === "ready" && state.value.length > 0 ? (
        <>
          <EvaluationsTable workspaceId={workspaceId} evaluations={state.value} withVersion />
          <p className="muted small spaced">
            Each figure is tasks solved, of the tasks that could be judged, with one attempt for each task and
            solver. It says how these solvers did on these tasks on that day, and no more.
          </p>
        </>
      ) : null}
    </main>
  );
}
