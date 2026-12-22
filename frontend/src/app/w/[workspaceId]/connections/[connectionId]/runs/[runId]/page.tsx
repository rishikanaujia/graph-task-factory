"use client";

// One run: how it stands, what was asked, what proposing found, and every task
// with each attempt and the check that refused it. Read again every second
// while it is waiting, at work or interrupted.
//
// What a model wrote (a title, a question, SQL) is shown as text.
// "Accepted" is explained where it is counted: it is evidence, not proof.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type RunDetail, type RunTask } from "@/api/client";
import { WorkCost } from "@/components/cost/WorkCost";
import { Notice } from "@/components/Notice";
import { RunState } from "@/components/runs/RunsTable";
import { useSession } from "@/components/session";
import { TaskStanding } from "@/components/tasks/TaskStanding";
import { ago, count } from "@/lib/connections";
import {
  checkLabel,
  countsLine,
  inRoleOrder,
  roleLabel,
  runUnderWay,
  shapeLabel,
  TASK_MEANS,
  taskLabel,
  taskLook,
  whereItIs,
} from "@/lib/runs";
import { usePolled } from "@/lib/usePolled";

function Task({ task, workspaceId }: { task: RunTask; workspaceId: string }) {
  const means = TASK_MEANS[task.status];
  return (
    <details className="task">
      <summary>
        <span className="task-place">{task.place}.</span>
        <span className="task-title">{task.title}</span>
        <span className="muted small">
          {shapeLabel(task.shape)}, {task.difficulty}
        </span>
        <span className={`state state-${taskLook(task)}`}>
          {taskLabel(task)}
          {task.status === "rejected by the checks" && task.failed_check ? `: ${checkLabel(task.failed_check)}` : ""}
        </span>
      </summary>
      <div className="task-body">
        {task.status === "pending" ? <p className="muted">Not worked yet.</p> : null}
        {task.question ? (
          <p>
            <span className="field-label">Question</span> {task.question}
          </p>
        ) : null}
        {task.status !== "accepted" && task.reason ? <p className="result-detail">{task.reason}</p> : null}
        {means ? <p className="muted small">{means}</p> : null}
        {task.status === "accepted" && task.task_id ? (
          <p>
            <Link className="link" href={`/w/${workspaceId}/tasks/${task.task_id}`}>
              Open the task
            </Link>{" "}
            to read its expected result and review it.{" "}
            {task.review ? <TaskStanding standing={task.review} /> : null}
          </p>
        ) : null}
        {task.status === "accepted" && !task.task_id ? (
          <p className="muted small">Its package is not recorded as a task.</p>
        ) : null}
        {task.attempts.map((attempt, index) => (
          <section key={index} className="attempt" aria-label={`Attempt ${index + 1}`}>
            <h4>
              Attempt {index + 1} of {task.attempts.length}
            </h4>
            {attempt.sql === null || attempt.sql === undefined ? (
              <p className="result-detail">The author gave no usable answer: {attempt.error || "no reason was recorded"}</p>
            ) : (
              <>
                {attempt.question && attempt.question !== task.question ? <p>{attempt.question}</p> : null}
                <pre className="sql">{attempt.sql}</pre>
              </>
            )}
            {attempt.checks.length > 0 ? (
              <ul className="checks">
                {attempt.checks.map((check) => (
                  <li key={check.name} className={check.passed ? "check-passed" : "check-failed"}>
                    <strong>
                      {check.passed ? "Passed" : "Failed"}: {checkLabel(check.name)}
                    </strong>{" "}
                    {check.detail}
                  </li>
                ))}
              </ul>
            ) : null}
            {attempt.solver_runs.length > 0 ? (
              <>
                <p className="field-label">What each solver run wrote, given only the question</p>
                <ul className="checks">
                  {attempt.solver_runs.map((run, n) => (
                    <li key={n}>
                      <strong>
                        Run {run.run ?? n + 1}: {run.outcome}
                      </strong>
                      {run.sql ? <pre className="sql">{run.sql}</pre> : null}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </section>
        ))}
        {task.advisory.length > 0 ? (
          <>
            <p className="field-label">Notes that decided nothing</p>
            <ul className="checks">
              {task.advisory.map((note) => (
                <li key={note.name}>
                  <strong>{checkLabel(note.name)}:</strong> {note.detail}
                </li>
              ))}
            </ul>
          </>
        ) : null}
      </div>
    </details>
  );
}

export default function RunPage() {
  const { workspaceId, connectionId, runId } = useParams<{ workspaceId: string; connectionId: string; runId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const connection = `/w/${workspaceId}/connections/${connectionId}`;
  const { state, reload } = usePolled<RunDetail>(
    `${workspaceId}/${connectionId}/${runId}`,
    () => api.run(workspaceId, connectionId, runId),
    runUnderWay,
  );
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [said, setSaid] = useState("");

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        There is no such run.{" "}
        <Link className="link" href={`/w/${workspaceId}/runs`}>
          All runs
        </Link>
      </Notice>
    ) : (
      <Notice title="The run could not be read">{state.message}</Notice>
    );
  }
  const run = state.value;
  const found = run.found;
  const where = whereItIs(run);
  const stoppable = run.status === "queued" || run.status === "running" || run.status === "interrupted";

  async function act(what: () => Promise<unknown>, then: string) {
    setBusy(true);
    setProblem("");
    setSaid("");
    try {
      await what();
      setSaid(then);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
      reload();
    }
  }

  return (
    <main className="content wide">
      <p className="small">
        <Link className="link" href={connection}>
          {run.connection_name}
        </Link>
      </p>
      <div className="heading">
        <h1>Run</h1>
        {canChange && run.status === "stopped" ? (
          <div className="actions">
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() =>
                void act(
                  () => api.carryOnRun(workspaceId, connectionId, run.id),
                  "Queued again. It carries on from what it decided when a runner takes it.",
                )
              }
            >
              Carry on
            </button>
          </div>
        ) : null}
        {canChange && (stoppable || run.status === "interrupted") ? (
          <div className="actions">
            {run.status === "interrupted" ? (
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() =>
                  void act(
                    () => api.carryOnRun(workspaceId, connectionId, run.id),
                    "Sent to the runner. It carries on when a runner takes it.",
                  )
                }
              >
                Carry on
              </button>
            ) : null}
            <button
              type="button"
              className="secondary"
              disabled={busy || (run.cancel_requested && run.status === "running")}
              onClick={() => void act(() => api.cancelRun(workspaceId, connectionId, run.id), "")}
            >
              {run.cancel_requested && run.status === "running" ? "Stopping" : "Cancel run"}
            </button>
          </div>
        ) : null}
      </div>

      <div className="result" aria-live="polite">
        <p className="result-head">
          <RunState run={run} />
          <span className="muted small">asked for {ago(run.requested_at)}</span>
        </p>
        {where ? <p>{where}</p> : null}
        {run.stopped ? <p className="result-detail">{run.stopped}</p> : null}
        {run.status === "stopped" ? (
          <p className="muted small">
            An owner raises the limit in{" "}
            <Link className="link" href={`/w/${workspaceId}/settings/cost`}>
              Settings, Cost
            </Link>
            . Carrying on is refused while the limit still stops it.
          </p>
        ) : null}
        {found && stoppable ? (
          <progress
            max={Math.max(run.tasks.length, 1)}
            value={run.tasks.length - run.counts.pending}
            aria-label="Tasks decided"
          />
        ) : null}
      </div>
      {problem ? (
        <p role="alert" className="problem spaced">
          {problem}
        </p>
      ) : null}
      {said ? (
        <p role="status" className="pending">
          {said}
        </p>
      ) : null}

      {run.tasks.length > 0 ? (
        <div className="tiles outcome" role="group" aria-label="What became of its tasks">
          {(
            [
              ["accepted", "Accepted", run.counts.accepted],
              ["ambiguous", "Ambiguous", run.counts.ambiguous],
              ["unsolved", "Unsolved", run.counts.unsolved],
              ["rejected", "Rejected by the checks", run.counts.rejected_by_the_checks],
              ["not-written", "Not written", run.counts.not_written],
              ["pending", "Not decided yet", run.counts.pending],
            ] as const
          )
            // A count of nothing is left out, as the sentence below leaves it out; accepted is always shown.
            .filter(([key, , n]) => key === "accepted" || n > 0)
            .map(([key, label, n]) => (
              <div key={key} className={`tile ${key}`}>
                <span className="tile-label">{label}</span>
                <span className="tile-figure">{count(n)}</span>
              </div>
            ))}
        </div>
      ) : null}

      <dl className="facts spaced">
        <div>
          <dt>Asked for</dt>
          <dd>
            {count(run.asked.count)} tasks; {run.asked.shapes.map(shapeLabel).join(", ")}; at most {run.asked.max_joins}{" "}
            {run.asked.max_joins === 1 ? "join" : "joins"}; {run.asked.repairs}{" "}
            {run.asked.repairs === 1 ? "repair" : "repairs"}
          </dd>
        </div>
        <div>
          <dt>Seed</dt>
          <dd>{run.seed}</dd>
        </div>
        <div>
          <dt>Marked columns&apos; names</dt>
          <dd>{run.asked.names_kept ? "Kept from the models" : "Sent to the models"}</dd>
        </div>
      </dl>

      <h2>Models</h2>
      {run.models.length === 0 ? (
        <p className="muted">Not recorded until a runner takes the run.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Role</th>
              <th scope="col">Model</th>
              <th scope="col">Provider</th>
            </tr>
          </thead>
          <tbody>
            {inRoleOrder(run.models).map((m) => (
              <tr key={m.role}>
                <th scope="row">{roleLabel(m.role)}</th>
                <td>{m.model}</td>
                <td>{m.provider}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <WorkCost cost={run.cost} what="run" />

      <h2>Proposing</h2>
      {found ? (
        <>
          <p>
            {count(found.outlines_drawn)} outlines drawn from the graph
            {found.duplicates > 0 ? `, ${count(found.duplicates)} more dropped as repeats` : ""}; {count(found.proposed)}{" "}
            proposed as tasks.{" "}
            {found.tried
              ? `Each was tried against the database before a model was asked about it; ${count(found.dropped_when_tried.length)} dropped.`
              : "They were not tried against the database before a model was asked."}
          </p>
          {found.dropped_when_tried.length > 0 ? (
            <details className="task">
              <summary>{count(found.dropped_when_tried.length)} dropped when their own query was tried against the database</summary>
              <ul className="checks task-body">
                {found.dropped_when_tried.map((o, n) => (
                  <li key={n}>
                    {o.outline} <span className="muted">{o.reason}</span>
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
          {found.refused.length > 0 ? (
            <details className="task">
              <summary>{count(found.refused.length)} the designer said nobody would ask</summary>
              <ul className="checks task-body">
                {found.refused.map((o, n) => (
                  <li key={n}>
                    {o.outline} <span className="muted">{o.reason}</span>
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
          {found.not_answered.length > 0 ? (
            <details className="task">
              <summary>{count(found.not_answered.length)} the designer gave no usable answer for</summary>
              <ul className="checks task-body">
                {found.not_answered.map((o, n) => (
                  <li key={n}>
                    {o.outline} <span className="muted">{o.reason}</span>
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
        </>
      ) : (
        <p className="pending">{run.status === "queued" || run.status === "running" ? "Not done yet." : "It was not done."}</p>
      )}

      <h2>Tasks</h2>
      {run.tasks.length > 0 ? (
        <>
          <p>{countsLine(run)}.</p>
          <p className="muted small">
            Accepted means every check passed, the last being that solver runs given only the question returned the
            reference result. That is evidence that the question can be answered and read one way, not proof that
            the SQL is right. A person&apos;s review comes next.
          </p>
          <div className="tasks">
            {run.tasks.map((task) => (
              <Task key={task.id} task={task} workspaceId={workspaceId} />
            ))}
          </div>
        </>
      ) : (
        <p className="pending">{found ? "No task was proposed." : "There are none until proposing is done."}</p>
      )}
    </main>
  );
}
