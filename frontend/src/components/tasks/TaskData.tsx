"use client";

// How one task's data stands, on its page: whether its reference SQL still
// returned its recorded result when last checked, when that was, which tables
// had changed, and the reason if it is stale. From here it is checked again,
// and a stale task is re-validated.
//
// "Still answers" is true as of when it was checked. It shows that the SQL
// returns the same result; it does not show that the task is still a good one.

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, type DataCheck, type Task } from "@/api/client";
import { DataStanding } from "@/components/tasks/DataStanding";
import { ago } from "@/lib/connections";
import { checkUnderWay, dataLabel, dataWhen } from "@/lib/dataChecks";
import { usePolled } from "@/lib/usePolled";

export function TaskData({
  workspaceId,
  task,
  canChange,
  onChanged,
}: {
  workspaceId: string;
  task: Task;
  canChange: boolean;
  /** Called when a check of this task has ended: the task is read again. */
  onChanged: () => void;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  // The check this page asked for, followed until it ends.
  const [asked, setAsked] = useState<DataCheck | null>(null);
  const { state } = usePolled<DataCheck | null>(
    `${workspaceId}/${task.id}/data-check/${asked?.id ?? ""}`,
    async () => (asked ? api.dataCheck(workspaceId, task.connection_id, asked.id) : null),
    (found) => found !== null && checkUnderWay(found),
  );
  const followed = state.status === "ready" ? state.value : asked;
  const underWay = followed !== null && checkUnderWay(followed);
  const was = useRef(false);
  useEffect(() => {
    if (was.current && !underWay) onChanged();
    was.current = underWay;
  }, [underWay, onChanged]);

  const latest = task.data_check ?? null;
  // The last check of all, when it learned nothing: said beside what is known, never in place of it.
  const last = task.data_checks[0];
  const earlier = task.data_checks.slice(1);

  async function act(what: () => Promise<void>) {
    setBusy(true);
    setProblem("");
    try {
      await what();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="result spaced" aria-labelledby="task-data-title" aria-live="polite">
      <h2 id="task-data-title">Its data</h2>
      <p className="result-head">
        <DataStanding standing={task.data} />
        <span className="muted small">{dataWhen(task)}</span>
      </p>
      {latest && latest.standing === "stale" ? <p className="result-detail">{latest.reason}</p> : null}
      {latest && latest.changed.length > 0 ? (
        <p className="small">
          {latest.changed.length === 1 ? "A table it reads had" : "Tables it reads had"} changed since it was
          validated: {latest.changed.map((c) => `${c.table} (${c.how})`).join("; ")}.
          {latest.standing === "answers" ? " Its result was the same all the same." : ""}
        </p>
      ) : null}
      {last && last.standing === "not_checked" ? (
        <p className="small">
          The last check, {ago(last.checked_at)}, learned nothing: {last.reason} What is said above is from the check
          before it.
        </p>
      ) : null}
      {followed && underWay ? <p className="small">Being checked now.</p> : null}
      {followed && followed.status === "failed" ? <p className="small">{followed.stopped}</p> : null}
      <p className="muted small">
        A check runs the reference SQL on the database as it is now and compares what comes back with the result
        above. It shows that the SQL returns the same result, as of when it ran; it does not show that the task is
        still a good one.
      </p>
      {problem ? (
        <p role="alert" className="problem">
          {problem}
        </p>
      ) : null}
      {canChange ? (
        <div className="actions">
          <button
            type="button"
            className="secondary"
            disabled={busy || underWay}
            onClick={() => void act(async () => setAsked(await api.checkTaskData(workspaceId, task.id)))}
          >
            {underWay ? "Checking" : "Check again"}
          </button>
        </div>
      ) : null}

      {task.data === "stale" ? (
        <div className="warning" role="note">
          <strong>This task is stale.</strong> Its recorded result is no longer what its SQL returns, so no solver
          can be judged on it, and a set holding it does not freeze.
          {canChange ? (
            <>
              <p>
                <strong>Re-validating</strong> puts the same title, question and SQL through all nine checks on the
                data as it is now. If every one passes, the task has a new revision whose expected result is what the
                SQL returns now, and it waits for review again. If a check refuses it, nothing changes and the task
                stays stale. It asks the solver&apos;s model, as every validation does. To change the question or the
                SQL instead, edit the task.
              </p>
              <div className="actions">
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      await api.revalidateTask(workspaceId, task.id);
                      router.push(`/w/${workspaceId}/tasks/${task.id}/edit`);
                    })
                  }
                >
                  Re-validate
                </button>
              </div>
            </>
          ) : (
            <p>An editor or an owner of this workspace can re-validate it.</p>
          )}
        </div>
      ) : null}

      {earlier.length > 0 ? (
        <details className="task">
          <summary>Earlier checks of this revision</summary>
          <ul className="checks task-body">
            {earlier.map((check, n) => (
              <li key={n}>
                <strong>{dataLabel(check.standing)}</strong> {ago(check.checked_at)}
                {check.origin === "build" ? ", after the graph was built" : ""}
                {check.reason ? `. ${check.reason}` : "."}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}
