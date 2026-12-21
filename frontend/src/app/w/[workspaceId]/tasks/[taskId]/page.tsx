"use client";

// One task: what a reviewer should know first, the review, then the question,
// the reference SQL, the result it returned, the part of the graph it uses,
// and the evidence that it passed the checks.
//
// Everything a model wrote, and every value from the database, is shown as
// text. A task is approved or rejected in review; it is never called correct.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type Task, type TaskPackage } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { AddToSet } from "@/components/tasks/AddToSet";
import { ResultTable } from "@/components/tasks/ResultTable";
import { TaskData } from "@/components/tasks/TaskData";
import { TaskHistory } from "@/components/tasks/TaskHistory";
import { TaskStanding } from "@/components/tasks/TaskStanding";
import { ago, count } from "@/lib/connections";
import { refusedBefore, shapeAndDifficulty } from "@/lib/edits";
import { checkLabel } from "@/lib/runs";
import {
  cautions,
  facetLabel,
  facetValue,
  filterKind,
  filterValues,
  reasonLabel,
  save,
  tableStateLabel,
} from "@/lib/tasks";
import { usePolled } from "@/lib/usePolled";

function GraphPart({ task, found, graphBase }: { task: Task; found: TaskPackage; graphBase: string }) {
  const outline = found.outline;
  const states = new Map((task.graph?.tables ?? []).map((t) => [t.name, t]));
  const joins = task.graph?.joins ?? [];
  const tables = outline?.tables.length ? outline.tables : found.tables.map((t) => t.name);
  return (
    <>
      {task.graph ? (
        <p className="muted small">
          Compared with the graph as built {task.graph.built_at ? ago(task.graph.built_at) : "at a time not recorded"}
          {task.graph.snapshot ? ` (snapshot ${task.graph.snapshot})` : ""}. A graph is as fresh as its last build.
        </p>
      ) : (
        <p className="muted small">{task.graph_problem || "There is no graph to compare with."}</p>
      )}
      <table className="table compact">
        <caption>Tables it reads</caption>
        <thead>
          <tr>
            <th scope="col">Table</th>
            <th scope="col">Now</th>
            <th scope="col">What is known</th>
          </tr>
        </thead>
        <tbody>
          {tables.map((name) => {
            const state = states.get(name);
            return (
              <tr key={name}>
                <th scope="row">
                  <Link className="link" href={`${graphBase}/table?name=${encodeURIComponent(name)}`}>
                    {name}
                  </Link>
                  {outline && outline.root === name ? <span className="muted small cell-sub">what the task is about</span> : null}
                </th>
                <td>{state ? tableStateLabel(state.state) : "Not compared"}</td>
                <td>{state?.detail ?? ""}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {outline && outline.joins.length > 0 ? (
        <table className="table compact">
          <caption>Joins it follows</caption>
          <thead>
            <tr>
              <th scope="col">Join</th>
              <th scope="col">Now</th>
            </tr>
          </thead>
          <tbody>
            {outline.joins.map((join, n) => {
              const now = joins.find(
                (j) =>
                  j.from_table === join.from_table &&
                  j.from_column === join.from_column &&
                  j.to_table === join.to_table &&
                  j.to_column === join.to_column,
              );
              return (
                <tr key={n}>
                  <th scope="row">
                    {join.from_table}.{join.from_column} = {join.to_table}.{join.to_column}
                  </th>
                  <td>
                    {!now
                      ? "Not compared"
                      : now.decision === "rejected"
                        ? `Rejected by a person since${now.waiting ? "; not in the graph yet" : ""}`
                        : !now.in_graph
                          ? "Not in the graph now"
                          : now.usable
                            ? `Used for tasks${now.decision === "confirmed" ? "; confirmed by a person" : ""}`
                            : "Not used for tasks today"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : null}
      {outline && outline.filters.length > 0 ? (
        <table className="table compact">
          <caption>Stored values it filters on</caption>
          <thead>
            <tr>
              <th scope="col">Column</th>
              <th scope="col">How</th>
              <th scope="col">Value, as stored</th>
              <th scope="col" className="number">
                Rows
              </th>
            </tr>
          </thead>
          <tbody>
            {outline.filters.map((filter, n) => (
              <tr key={n}>
                <th scope="row">
                  {filter.table}.{filter.column}
                </th>
                <td>{filterKind(filter.kind)}</td>
                <td>{filterValues(filter)}</td>
                <td className="number">{filter.rows === null || filter.rows === undefined ? "unknown" : count(filter.rows)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {!outline ? (
        <p className="muted">
          This revision has no outline: a person edited its SQL beyond the outline the task was drawn from.
        </p>
      ) : null}
    </>
  );
}

export default function TaskPage() {
  const { workspaceId, taskId } = useParams<{ workspaceId: string; taskId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const { state, reload } = usePolled<Task>(`${workspaceId}/${taskId}`, () => api.task(workspaceId, taskId), () => false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        There is no such task.{" "}
        <Link className="link" href={`/w/${workspaceId}/tasks`}>
          All tasks
        </Link>
      </Notice>
    ) : (
      <Notice title="The task could not be read">{state.message}</Notice>
    );
  }
  const task = state.value;
  const found = task.package ?? null;
  const warn = cautions(task);
  const connection = `/w/${workspaceId}/connections/${task.connection_id}`;
  const latest = task.reviews[0];

  async function act(what: () => Promise<unknown>, then?: () => void) {
    setBusy(true);
    setProblem("");
    try {
      await what();
      then?.();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  function decide(decision: "approved" | "rejected") {
    void act(
      () =>
        api.reviewTask(workspaceId, task.id, {
          revision: task.revision,
          decision,
          reason: decision === "rejected" ? reason : "",
          note: decision === "rejected" ? note : "",
        }),
      () => {
        setRejecting(false);
        setReason("");
        setNote("");
        reload();
      },
    );
  }

  return (
    <main className="content wide">
      <p className="small">
        <Link className="link" href={`/w/${workspaceId}/tasks`}>
          Tasks
        </Link>
      </p>
      <div className="heading">
        <h1>{task.title}</h1>
        <div className="actions">
          {canChange ? (
            <Link className="secondary" href={`/w/${workspaceId}/tasks/${task.id}/edit`}>
              Edit
            </Link>
          ) : null}
          <button
            type="button"
            className="secondary"
            disabled={busy || !found}
            onClick={() => void act(async () => save(await api.downloadTask(workspaceId, task.id)))}
          >
            Download
          </button>
        </div>
      </div>
      <p className="muted">
        {shapeAndDifficulty(task)}. From{" "}
        <Link className="link" href={connection}>
          {task.connection_name}
        </Link>
        , accepted {ago(task.created_at)} in{" "}
        <Link className="link" href={`${connection}/runs/${task.run_id}`}>
          this run
        </Link>
        . Revision {task.revision}
        {task.revisions > 1 ? ` of ${task.revisions}` : ""}.
      </p>
      {task.edited ? (
        <div className="result spaced" role="note">
          {task.origin === "revalidated" ? (
            <p>
              <strong>This revision was re-validated.</strong> Its question and SQL are as they were; its expected
              result is what the SQL returned when it was put through the checks again. It waits for review like
              any other. {refusedBefore(task)}
            </p>
          ) : (
            <p>
              <strong>This revision was edited by a person.</strong> It passed the same checks a generated task
              passes, and waits for review like any other. {refusedBefore(task)}
            </p>
          )}
          {task.left_outline ? (
            <p className="muted small">
              Its SQL is no longer the outline the task was drawn from, so its shape and difficulty were not measured:
              nobody measured the task the person wrote.
            </p>
          ) : null}
        </div>
      ) : null}

      {warn.length > 0 ? (
        <div className="warning spaced" role="note">
          <strong>Before you decide</strong>
          <ul>
            {warn.map((sentence, n) => (
              <li key={n}>{sentence}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="task-layout">
        <div className="task-main">
          {found ? (
            <>
              <h2 className="first">Question</h2>
              <p className="question">{found.question}</p>

              <h2>Reference SQL</h2>
              <pre className="sql">{found.sql}</pre>
              <p className="muted small">Written for {found.dialect}. One read-only statement.</p>

              <h2>Expected result</h2>
              <p className="muted small">
                What the reference SQL returned when the task was validated. It was produced by running the SQL, never
                stated by a model.
              </p>
              <ResultTable found={found} />

              <h2>The part of the graph it uses</h2>
              <GraphPart task={task} found={found} graphBase={`${connection}/graph`} />

              <h2>What makes it hard</h2>
              <dl className="facts">
                {Object.entries(found.facets).map(([name, value]) => (
                  <div key={name}>
                    <dt>{facetLabel(name)}</dt>
                    <dd>{facetValue(value)}</dd>
                  </div>
                ))}
              </dl>

              <h2>Checks</h2>
              <ul className="check-marks" aria-label="Each check at a glance">
                {found.checks.map((check) => (
                  <li key={check.name} className={check.passed ? "check-passed" : "check-failed"}>
                    <span aria-hidden="true">{check.passed ? "✓" : "✗"}</span>
                    {checkLabel(check.name)}
                  </li>
                ))}
              </ul>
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
              {found.solver_runs.length > 0 ? (
                <details className="task">
                  <summary>What each solver run wrote, given only the question</summary>
                  <ul className="checks task-body">
                    {found.solver_runs.map((run, n) => (
                      <li key={n}>
                        <strong>
                          Run {run.run ?? n + 1}: {run.outcome}
                        </strong>
                        {run.sql ? <pre className="sql">{run.sql}</pre> : null}
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null}
              {found.advisory.length > 0 ? (
                <>
                  <p className="field-label spaced">Notes that decided nothing</p>
                  <ul className="checks">
                    {found.advisory.map((check) => (
                      <li key={check.name}>
                        <strong>{checkLabel(check.name)}:</strong> {check.detail}
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
              {found.attempts.length > 1 ? (
                <details className="task">
                  <summary>{count(found.attempts.length - 1)} earlier attempts the checks refused</summary>
                  <ul className="checks task-body">
                    {found.attempts.slice(0, -1).map((attempt, n) => (
                      <li key={n}>
                        <strong>{attempt.refused_by ? `Refused by ${checkLabel(attempt.refused_by)}` : "No usable answer"}</strong>{" "}
                        {attempt.reason || attempt.error}
                        {attempt.sql ? <pre className="sql">{attempt.sql}</pre> : null}
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null}

              <h2>Where it came from</h2>
              <dl className="facts">
                {(["designer", "author", "solver"] as const).map((who) =>
                  found.provenance[who] ? (
                    <div key={who}>
                      <dt>{facetLabel(who)}</dt>
                      <dd>{found.provenance[who]}</dd>
                    </div>
                  ) : null,
                )}
                <div>
                  <dt>Validated on snapshot</dt>
                  <dd>{task.snapshot || "Not recorded"}</dd>
                </div>
                <div>
                  <dt>Result fingerprint</dt>
                  <dd className="fingerprint">{task.result_fingerprint ?? "Not recorded"}</dd>
                </div>
              </dl>
            </>
          ) : (
            <p className="pending">
              The task&apos;s question, SQL and result cannot be shown: {task.package_problem || "its package could not be read."}
            </p>
          )}

          <TaskHistory workspaceId={workspaceId} taskId={task.id} canChange={canChange} onChanged={reload} />

          {task.reviews.length > 1 ? (
            <>
              <h2>Every review</h2>
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">When</th>
                    <th scope="col">Who</th>
                    <th scope="col">Decision</th>
                    <th scope="col">Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {task.reviews.map((review) => (
                    <tr key={review.number}>
                      <td>{ago(review.reviewed_at)}</td>
                      <td>{review.reviewed_by ?? "Someone since removed"}</td>
                      <td>{review.decision === "approved" ? "Approved" : "Rejected in review"}</td>
                      <td>
                        {review.reason ? reasonLabel(review.reason) : ""}
                        {review.note ? <span className="muted small cell-sub">{review.note}</span> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : null}
        </div>
        {/* What a person decides about the task stays in view beside what they read to decide it. */}
        <aside className="task-side" aria-label="Decide about this task">
          <section className="result spaced" aria-labelledby="review-title">
            <h2 id="review-title">Review</h2>
            <p className="result-head">
              <TaskStanding standing={task.standing} />
              {latest ? (
                <span className="muted small">
                  by {latest.reviewed_by ?? "someone since removed"}, {ago(latest.reviewed_at)}
                </span>
              ) : null}
            </p>
            {latest && latest.decision === "rejected" ? (
              <p className="result-detail">
                {reasonLabel(latest.reason)}
                {latest.note ? `: ${latest.note}` : "."}
              </p>
            ) : null}
            <p className="muted small">
              The checks accepted this task: every one passed, the last being that solver runs given only the question
              returned the reference result. That is evidence that the question can be answered and read one way, not
              proof that the SQL is right. Review is your judgement of it, and changes nothing about the checks.
            </p>
            {problem ? (
              <p role="alert" className="problem">
                {problem}
              </p>
            ) : null}
            {canChange && !rejecting ? (
              <div className="actions">
                <button type="button" className="primary" disabled={busy || task.standing === "approved"} onClick={() => decide("approved")}>
                  Approve
                </button>
                <button type="button" className="secondary destructive" disabled={busy} onClick={() => setRejecting(true)}>
                  Reject
                </button>
              </div>
            ) : null}
            {canChange && rejecting ? (
              <form
                className="form"
                onSubmit={(event) => {
                  event.preventDefault();
                  decide("rejected");
                }}
              >
                <fieldset className="field">
                  <legend className="field-label">Why is it rejected?</legend>
                  {task.rejection_reasons.map((value) => (
                    <label className="check" key={value}>
                      <input type="radio" name="reason" checked={reason === value} onChange={() => setReason(value)} />
                      <span>{reasonLabel(value)}</span>
                    </label>
                  ))}
                </fieldset>
                <label className="field">
                  <span className="field-label">{reason === "other" ? "What is the reason?" : "A note (optional)"}</span>
                  <textarea rows={3} value={note} onChange={(event) => setNote(event.target.value)} />
                </label>
                <div className="actions">
                  <button type="submit" className="danger" disabled={busy || !reason || (reason === "other" && !note.trim())}>
                    Reject task
                  </button>
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      setRejecting(false);
                      setProblem("");
                    }}
                  >
                    Cancel
                  </button>
                </div>
              </form>
            ) : null}
            {!canChange ? <p className="muted small">An editor or an owner of this workspace can review it.</p> : null}
          </section>

          <TaskData workspaceId={workspaceId} task={task} canChange={canChange} onChanged={reload} />

          <section className="result" aria-labelledby="sets-title">
            <h2 id="sets-title">Task sets</h2>
            {task.sets.length > 0 ? (
              <p>
                In{" "}
                {task.sets.map((set, n) => (
                  <span key={set.id}>
                    {n > 0 ? ", " : ""}
                    <Link className="link" href={`/w/${workspaceId}/tasks/sets/${set.id}`}>
                      {set.name}
                    </Link>
                  </span>
                ))}
                .
              </p>
            ) : (
              <p className="muted">In no task set.</p>
            )}
            {canChange && task.standing === "approved" ? (
              <AddToSet
                workspaceId={workspaceId}
                connectionId={task.connection_id}
                taskIds={[task.id]}
                alreadyIn={task.sets.map((s) => s.id)}
                onAdded={reload}
              />
            ) : null}
            {canChange && task.standing !== "approved" ? (
              <p className="muted small">Only an approved task is gathered into a set.</p>
            ) : null}
          </section>
        </aside>
      </div>
    </main>
  );
}
