"use client";

// One revision of a task that is not the task as it stands: what it asked,
// its reference SQL, the result it returned, and the checks it passed. From
// here it can be made the task again. Restoring checks nothing: it is the
// package that passed then, and it stands in review as it was reviewed.
//
// Everything a model or a person wrote, and every value from the database,
// is shown as text.

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type TaskRevision } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { ResultTable } from "@/components/tasks/ResultTable";
import { TaskStanding } from "@/components/tasks/TaskStanding";
import { ago } from "@/lib/connections";
import { originLabel, refusedBefore, shapeAndDifficulty } from "@/lib/edits";
import { checkLabel } from "@/lib/runs";
import { reasonLabel } from "@/lib/tasks";
import { usePolled } from "@/lib/usePolled";

export default function RevisionPage() {
  const { workspaceId, taskId, number } = useParams<{ workspaceId: string; taskId: string; number: string }>();
  const { session } = useSession();
  const router = useRouter();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const task = `/w/${workspaceId}/tasks/${taskId}`;
  const { state } = usePolled<TaskRevision>(
    `${workspaceId}/${taskId}/${number}`,
    () => api.taskRevision(workspaceId, taskId, number),
    () => false,
  );
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        The task has no such revision.{" "}
        <Link className="link" href={task}>
          The task
        </Link>
      </Notice>
    ) : (
      <Notice title="The revision could not be read">{state.message}</Notice>
    );
  }
  const revision = state.value;
  const found = revision.package ?? null;

  async function restore() {
    setBusy(true);
    setProblem("");
    try {
      await api.restoreTaskRevision(workspaceId, taskId, revision.number);
      router.push(task);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      setBusy(false);
    }
  }

  return (
    <main className="content wide">
      <p className="small">
        <Link className="link" href={task}>
          The task
        </Link>
      </p>
      <h1>
        Revision {revision.number}: {revision.title}
      </h1>
      <p className="muted">
        {shapeAndDifficulty(revision)}. {originLabel(revision)}, {ago(revision.created_at)}.{" "}
        {refusedBefore(revision)}
      </p>
      {revision.current ? (
        <p className="result">
          This revision is the task as it stands.{" "}
          <Link className="link" href={task}>
            Read the task
          </Link>
        </p>
      ) : (
        <div className="warning" role="note">
          <strong>This is not the task as it stands.</strong> It is an earlier or a later revision of it, kept as it
          was. Task sets and reviews work on the current revision.
        </div>
      )}

      <section className="result spaced" aria-labelledby="review-title">
        <h2 id="review-title">How this revision stands in review</h2>
        <p className="result-head">
          <TaskStanding standing={revision.standing} />
          {revision.reviews[0] ? (
            <span className="muted small">
              by {revision.reviews[0].reviewed_by ?? "someone since removed"}, {ago(revision.reviews[0].reviewed_at)}
            </span>
          ) : null}
        </p>
        {revision.reviews[0]?.decision === "rejected" ? (
          <p className="result-detail">
            {reasonLabel(revision.reviews[0].reason)}
            {revision.reviews[0].note ? `: ${revision.reviews[0].note}` : "."}
          </p>
        ) : null}
      </section>

      {!revision.current ? (
        <section className="result spaced" aria-labelledby="restore-title">
          <h2 id="restore-title">Make this the task again</h2>
          <p>
            Restoring makes revision {revision.number} the task as it stands. Nothing is checked again and no revision
            is added: it is the package that passed the checks {ago(revision.created_at)}, and it stands in review as
            it was reviewed. Whether its data has changed since is not looked at.
          </p>
          <p className="muted small">
            Frozen versions and past evaluations are not touched: each holds the revision it was made with. A task set
            holding the task will show this revision.{" "}
            <Link className="link" href={`${task}/revisions/${revision.number}/compare/current`}>
              Compare it with the task as it stands
            </Link>
          </p>
          {problem ? (
            <p role="alert" className="problem">
              {problem}
            </p>
          ) : null}
          {canChange ? (
            <div className="actions">
              <button type="button" className="primary" disabled={busy} onClick={() => void restore()}>
                {busy ? "Restoring" : `Restore revision ${revision.number}`}
              </button>
            </div>
          ) : (
            <p className="muted small">An editor or an owner of this workspace can restore it.</p>
          )}
        </section>
      ) : null}

      {found ? (
        <>
          <h2>Question</h2>
          <p className="question">{found.question}</p>
          <h2>Reference SQL</h2>
          <pre className="sql">{found.sql}</pre>
          <h2>Expected result</h2>
          <p className="muted small">What the reference SQL returned when this revision was validated.</p>
          <ResultTable found={found} />
          <h2>Checks</h2>
          <ul className="checks">
            {found.checks.map((check) => (
              <li key={check.name} className={check.passed ? "check-passed" : "check-failed"}>
                <strong>
                  {check.passed ? "Passed" : "Failed"}: {checkLabel(check.name)}
                </strong>{" "}
                {check.detail}
              </li>
            ))}
          </ul>
          <dl className="facts">
            <div>
              <dt>Validated on snapshot</dt>
              <dd>{revision.snapshot || "Not recorded"}</dd>
            </div>
            <div>
              <dt>Result fingerprint</dt>
              <dd className="fingerprint">{revision.result_fingerprint ?? "Not recorded"}</dd>
            </div>
          </dl>
        </>
      ) : (
        <p className="pending">
          This revision&apos;s question, SQL and result cannot be shown:{" "}
          {revision.package_problem || "its package could not be read."}
        </p>
      )}
    </main>
  );
}
