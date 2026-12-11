"use client";

// A task's revisions and its edits, on the task's page: which revision is the
// task as it stands, what each came from, and the edits that did not become
// one, each with the check that refused it. Text a person typed is shown as text.

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, type TaskEdit, type TaskRevisions } from "@/api/client";
import { TaskStanding } from "@/components/tasks/TaskStanding";
import { ago } from "@/lib/connections";
import { editLook, editSays, editStatusLabel, editUnderWay, originLabel, refusedBefore, shapeAndDifficulty, whyLabel } from "@/lib/edits";
import { usePolled } from "@/lib/usePolled";

type Found = { revisions: TaskRevisions; edits: TaskEdit[] };

export function TaskHistory({
  workspaceId,
  taskId,
  canChange,
  onChanged,
}: {
  workspaceId: string;
  taskId: string;
  canChange: boolean;
  /** Called when an edit under way has been decided: the task itself may have changed. */
  onChanged: () => void;
}) {
  const base = `/w/${workspaceId}/tasks/${taskId}`;
  const [problem, setProblem] = useState("");
  const { state, reload } = usePolled<Found>(
    `${workspaceId}/${taskId}/history`,
    async () => {
      const [revisions, edits] = await Promise.all([api.taskRevisions(workspaceId, taskId), api.taskEdits(workspaceId, taskId)]);
      return { revisions, edits };
    },
    (found) => found.edits.some(editUnderWay),
  );
  // When an edit that was under way has been decided, the task itself is read again: it may have a new revision.
  const underWay = state.status === "ready" && state.value.edits.some(editUnderWay);
  const was = useRef(false);
  useEffect(() => {
    if (was.current && !underWay) onChanged();
    was.current = underWay;
  }, [underWay, onChanged]);

  if (state.status === "loading") return null;
  if (state.status === "failed") {
    return <p className="pending">The task&apos;s revisions and edits could not be read: {state.message}</p>;
  }
  const { revisions, edits } = state.value;
  const others = edits.filter((edit) => edit.status !== "passed");

  async function withdraw(edit: TaskEdit) {
    setProblem("");
    try {
      await api.withdrawTaskEdit(workspaceId, taskId, edit.id);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    }
    reload();
  }

  return (
    <>
      <h2>Revisions</h2>
      {revisions.revisions.length === 1 ? (
        <p className="muted">This task is as a run generated it: revision 1. Nobody has edited it.</p>
      ) : (
        <>
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Revision</th>
                <th scope="col">Made</th>
                <th scope="col">Shape and difficulty</th>
                <th scope="col">In review</th>
                <th scope="col">Compare</th>
              </tr>
            </thead>
            <tbody>
              {revisions.revisions.map((revision) => (
                <tr key={revision.number}>
                  <th scope="row">
                    <Link className="link" href={revision.current ? base : `${base}/revisions/${revision.number}`}>
                      Revision {revision.number}
                    </Link>
                    {revision.current ? <span className="muted small cell-sub">the task as it stands</span> : null}
                    <span className="small cell-sub">{revision.title}</span>
                  </th>
                  <td>
                    {originLabel(revision)}
                    <span className="muted small cell-sub">{ago(revision.created_at)}</span>
                    {refusedBefore(revision) ? <span className="muted small cell-sub">{refusedBefore(revision)}</span> : null}
                  </td>
                  <td>
                    {shapeAndDifficulty(revision)}
                    {revision.left_outline ? <span className="muted small cell-sub">edited beyond its outline</span> : null}
                  </td>
                  <td>
                    <TaskStanding standing={revision.standing} />
                  </td>
                  <td>
                    {revision.current ? (
                      ""
                    ) : (
                      <Link className="link" href={`${base}/revisions/${revision.number}/compare/${revisions.current}`}>
                        With revision {revisions.current}
                      </Link>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <details className="task">
            <summary>Which revision was the task when</summary>
            <ul className="checks task-body">
              {revisions.history.map((moment, n) => (
                <li key={n}>
                  <strong>
                    {whyLabel(moment.why)}: revision {moment.revision}
                  </strong>{" "}
                  {moment.was ? `in place of revision ${moment.was}, ` : ""}
                  {ago(moment.at)}
                  {moment.by ? ` by ${moment.by}` : ""}.
                </li>
              ))}
            </ul>
          </details>
        </>
      )}

      {others.length > 0 ? (
        <>
          <h2>Edits that did not become a revision</h2>
          <p className="muted small">
            An edit changes the task only if every check passes. These changed nothing, and are kept so that it can be
            seen what was tried.
          </p>
          {problem ? (
            <p role="alert" className="problem">
              {problem}
            </p>
          ) : null}
          <ul className="checks">
            {others.map((edit) => (
              <li key={edit.id}>
                <span className={`state state-${editLook(edit.status)}`}>{editStatusLabel(edit)}</span>{" "}
                <strong>{edit.title}</strong>{" "}
                <span className="muted small">
                  from revision {edit.from_revision}, {ago(edit.requested_at)}
                  {edit.requested_by ? ` by ${edit.requested_by}` : ""}
                </span>
                {editSays(edit) ? <p className="result-detail">{editSays(edit)}</p> : null}
                {editUnderWay(edit) ? (
                  <p className="small">
                    <Link className="link" href={`${base}/edit`}>
                      Follow it
                    </Link>
                    {canChange && edit.status === "queued" ? (
                      <>
                        {" · "}
                        <button type="button" className="link" onClick={() => void withdraw(edit)}>
                          Withdraw it
                        </button>
                      </>
                    ) : null}
                  </p>
                ) : (
                  <details className="task">
                    <summary>What was asked for</summary>
                    <div className="task-body">
                      <p className="question">{edit.question}</p>
                      <pre className="sql">{edit.sql}</pre>
                    </div>
                  </details>
                )}
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </>
  );
}
