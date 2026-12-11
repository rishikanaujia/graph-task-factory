"use client";

// One evaluation: how it stands, each solver's figure, and a grid of the
// version's tasks by solver. A task opens to its attempts: the question every
// solver was given, the SQL each wrote, and the tables each was shown. Read
// again every second while it is waiting, at work or interrupted.
//
// What a model wrote is shown as text. A task's reference SQL and expected
// result are not on this page: they are on the task's own page.

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type Evaluation, type EvaluationDetail, type EvaluationTask, type EvaluationTaskDetail } from "@/api/client";
import { WorkCost } from "@/components/cost/WorkCost";
import { Notice } from "@/components/Notice";
import { RunState } from "@/components/runs/RunsTable";
import { useSession } from "@/components/session";
import { moment } from "@/lib/audit";
import { ago, count } from "@/lib/connections";
import { evaluationUnderWay, figure, judgedLine, solverName, standingLabel, wayLabel, whereItIs } from "@/lib/evaluations";
import { shapeAndDifficulty } from "@/lib/edits";
import { save } from "@/lib/tasks";
import { usePolled } from "@/lib/usePolled";

type Loaded = { evaluation: EvaluationDetail; others: Evaluation[] };

function Attempts({ workspaceId, evaluation, task }: { workspaceId: string; evaluation: EvaluationDetail; task: EvaluationTask }) {
  // Asked for again when the task has more attempts than were read: an evaluation at work adds them.
  const { state } = usePolled<EvaluationTaskDetail>(
    `${evaluation.id}/${task.place}/${task.attempts.length}`,
    () => api.evaluationTask(workspaceId, evaluation.id, task.place),
    () => false,
  );
  if (state.status === "loading") return <p className="muted">Loading</p>;
  if (state.status === "failed") {
    return (
      <p role="alert" className="problem">
        {state.message}
      </p>
    );
  }
  const found = state.value;
  return (
    <>
      {found.question !== null && found.question !== undefined ? (
        <p>
          <span className="field-label">The question every solver was given</span> {found.question}
        </p>
      ) : (
        <p className="muted small">The question could not be read just now: {found.question_problem}</p>
      )}
      <p className="small">
        <Link className="link" href={`/w/${workspaceId}/tasks/${found.task_id}`}>
          Open the task
        </Link>{" "}
        for its reference SQL and expected result. No solver was shown either.
      </p>
      {found.attempts.map((attempt) => {
        const solver = evaluation.solvers[attempt.solver];
        return (
          <section key={attempt.solver} className="attempt" aria-label={solver ? solverName(solver) : "A solver"}>
            <h4>
              {solver ? wayLabel(solver.show) : "A solver"}{" "}
              <span className={`state state-${attempt.solved ? "ok" : "failed"}`}>
                {attempt.solved ? "Solved" : "Not solved"}
              </span>
            </h4>
            <p className="muted small">
              {attempt.provider} {attempt.model}. Outcome: {attempt.outcome}.
            </p>
            {attempt.sql ? <pre className="sql">{attempt.sql}</pre> : <p className="result-detail">It wrote no SQL.</p>}
            <p className="small">
              Shown {count(attempt.tables_shown.length)} {attempt.tables_shown.length === 1 ? "table" : "tables"}:{" "}
              {attempt.tables_shown.join(", ") || "none"}.
              {attempt.reference_tables_shown === false ? (
                <strong> The tables the task reads were not all among them.</strong>
              ) : null}
            </p>
          </section>
        );
      })}
    </>
  );
}

function TaskRow({ workspaceId, evaluation, task }: { workspaceId: string; evaluation: EvaluationDetail; task: EvaluationTask }) {
  const [open, setOpen] = useState(false);
  const made = new Map(task.attempts.map((a) => [a.solver, a]));
  return (
    <details className="task" onToggle={(event) => setOpen((event.target as HTMLDetailsElement).open)}>
      <summary>
        <span className="task-place">{task.place}.</span>
        <span className="task-title">{task.title}</span>
        <span className="muted small">
          {shapeAndDifficulty(task)}
        </span>
        {task.standing === "judged" ? (
          <span className="cells" aria-label="Each solver, in order">
            {evaluation.solvers.map((solver) => {
              const attempt = made.get(solver.number);
              const look = attempt === undefined ? "none" : attempt.solved ? "ok" : "failed";
              const said = attempt === undefined ? "not attempted yet" : attempt.solved ? "solved" : "not solved";
              return (
                <span key={solver.number} className={`cell state state-${look}`} title={`${solverName(solver)}: ${said}`}>
                  <span className="visually-hidden">{solverName(solver)}: </span>
                  {attempt === undefined ? "…" : attempt.solved ? "Solved" : "Not solved"}
                </span>
              );
            })}
          </span>
        ) : (
          <span className={`state state-${task.standing === "pending" ? "none" : "testing"}`}>
            {standingLabel(task.standing)}
          </span>
        )}
      </summary>
      <div className="task-body">
        {task.standing === "not_judged" ? (
          <p className="result-detail">
            {task.reason} No solver was asked about it, and it is left out of every figure.
          </p>
        ) : null}
        {task.standing === "pending" ? <p className="muted">Not looked at yet.</p> : null}
        {open && task.standing !== "pending" ? <Attempts workspaceId={workspaceId} evaluation={evaluation} task={task} /> : null}
      </div>
    </details>
  );
}

export default function EvaluationPage() {
  const { workspaceId, evaluationId } = useParams<{ workspaceId: string; evaluationId: string }>();
  const { session } = useSession();
  const router = useRouter();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const { state, reload } = usePolled<Loaded>(
    `${workspaceId}/${evaluationId}`,
    async () => {
      const evaluation = await api.evaluation(workspaceId, evaluationId);
      // The other evaluations of the same version: the only ones this one is compared with.
      const same = await api.evaluations(workspaceId, { set: evaluation.set_id, version: evaluation.version });
      return { evaluation, others: same.filter((e) => e.id !== evaluation.id && e.status === "finished") };
    },
    (loaded) => evaluationUnderWay(loaded.evaluation),
  );
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [said, setSaid] = useState("");
  const [other, setOther] = useState("");

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        There is no such evaluation.{" "}
        <Link className="link" href={`/w/${workspaceId}/evaluations`}>
          All evaluations
        </Link>
      </Notice>
    ) : (
      <Notice title="The evaluation could not be read">{state.message}</Notice>
    );
  }
  const { evaluation, others } = state.value;
  const where = whereItIs(evaluation);
  const stoppable = evaluationUnderWay(evaluation);
  const version = `/w/${workspaceId}/tasks/sets/${evaluation.set_id}/versions/${evaluation.version}`;
  const withOther = other || others[0]?.id || "";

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
        <Link className="link" href={version}>
          {evaluation.set_name}, version {evaluation.version}
        </Link>
      </p>
      <div className="heading">
        <h1>Evaluation</h1>
        <div className="actions">
          {canChange && evaluation.status === "stopped" ? (
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() =>
                void act(
                  () => api.carryOnEvaluation(workspaceId, evaluation.id),
                  "Queued again. It carries on from what it decided when a runner takes it.",
                )
              }
            >
              Carry on
            </button>
          ) : null}
          {canChange && evaluation.status === "interrupted" ? (
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() =>
                void act(
                  () => api.carryOnEvaluation(workspaceId, evaluation.id),
                  "Sent to the runner. It carries on when a runner takes it.",
                )
              }
            >
              Carry on
            </button>
          ) : null}
          {canChange && stoppable ? (
            <button
              type="button"
              className="secondary"
              disabled={busy || (evaluation.cancel_requested && evaluation.status === "running")}
              onClick={() => void act(() => api.cancelEvaluation(workspaceId, evaluation.id), "")}
            >
              {evaluation.cancel_requested && evaluation.status === "running" ? "Stopping" : "Cancel evaluation"}
            </button>
          ) : null}
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={() => void act(async () => save(await api.downloadEvaluation(workspaceId, evaluation.id)), "")}
          >
            Download results
          </button>
        </div>
      </div>

      <div className="result" aria-live="polite">
        <p className="result-head">
          <RunState run={evaluation} />
          <span className="muted small">
            asked for {ago(evaluation.requested_at)}
            {evaluation.requested_by ? ` by ${evaluation.requested_by}` : ""}
          </span>
        </p>
        {where ? <p>{where}</p> : null}
        {evaluation.stopped ? <p className="result-detail">{evaluation.stopped}</p> : null}
        {evaluation.status === "stopped" ? (
          <p className="muted small">
            An owner raises the limit in{" "}
            <Link className="link" href={`/w/${workspaceId}/settings/cost`}>
              Settings, Cost
            </Link>
            . Carrying on is refused while the limit still stops it.
          </p>
        ) : null}
        {stoppable && evaluation.stage === "working" ? (
          <progress max={Math.max(evaluation.tasks, 1)} value={evaluation.tasks - evaluation.pending} aria-label="Tasks looked at" />
        ) : null}
        {evaluation.status === "failed" || evaluation.status === "cancelled" || evaluation.status === "stopped" ? (
          <p className="muted small">
            It did not go to its end, so its figures are of part of the version and it is not compared with another.
          </p>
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

      <h2>Solved, of the tasks judged</h2>
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Solver</th>
            <th scope="col">Model</th>
            <th scope="col">Solved</th>
          </tr>
        </thead>
        <tbody>
          {evaluation.solvers.map((solver) => (
            <tr key={solver.number}>
              <th scope="row">{wayLabel(solver.show)}</th>
              <td>
                {solver.model}
                <span className="muted small cell-sub">{solver.provider}</span>
              </td>
              <td>
                <span className="figure">{figure(solver)}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small spaced">
        Of the version&apos;s {count(evaluation.tasks)} {evaluation.tasks === 1 ? "task" : "tasks"}: {judgedLine(evaluation)}.
        One attempt for each task and solver. A figure says how a solver did on these tasks that day; it is not a
        measure of a model, and a task no solver solved may be a hard task or a poor one.
      </p>

      <dl className="facts spaced">
        <div>
          <dt>Version</dt>
          <dd>
            {evaluation.set_name}, version {evaluation.version}, of {evaluation.connection_name}
            <span className="muted small cell-sub fingerprint">{evaluation.fingerprint}</span>
          </dd>
        </div>
        <div>
          <dt>The graph solvers were shown</dt>
          <dd>{evaluation.graph_built_at ? `As built ${moment(evaluation.graph_built_at)}` : "A build that is no longer kept"}</dd>
        </div>
        <div>
          <dt>Finished</dt>
          <dd>{evaluation.finished_at ? moment(evaluation.finished_at) : "Not yet"}</dd>
        </div>
      </dl>

      {evaluation.status === "finished" ? (
        <section className="result spaced" aria-labelledby="compare-title">
          <h2 id="compare-title">Compare</h2>
          {others.length === 0 ? (
            <p className="muted">
              There is no other finished evaluation of this version to compare with. Only two evaluations of the
              same version are compared: they are of the same tasks.
            </p>
          ) : (
            <div className="field-row">
              <label className="field">
                <span className="field-label">With another evaluation of this version</span>
                <select value={withOther} onChange={(event) => setOther(event.target.value)}>
                  {others.map((e) => (
                    <option key={e.id} value={e.id}>
                      {moment(e.requested_at)}: {e.solvers.map(solverName).join("; ")}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                className="secondary"
                onClick={() => router.push(`/w/${workspaceId}/evaluations/${evaluation.id}/compare/${withOther}`)}
              >
                Compare
              </button>
            </div>
          )}
        </section>
      ) : null}

      <h2>Tasks</h2>
      <p className="muted small">
        In the version&apos;s order. For each judged task, one mark for each solver, in the order above. Open a
        task for what each solver wrote.
      </p>
      <div className="tasks">
        {evaluation.results.map((task) => (
          <TaskRow key={task.place} workspaceId={workspaceId} evaluation={evaluation} task={task} />
        ))}
      </div>

      <WorkCost cost={evaluation.cost} what="evaluation" />
    </main>
  );
}
