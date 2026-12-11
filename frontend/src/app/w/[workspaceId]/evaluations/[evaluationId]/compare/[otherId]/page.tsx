"use client";

// Two finished evaluations of one version, side by side. For a pair of
// solvers, one from each, the tasks are counted four ways: solved by both, by
// the first only, by the second only, by neither. Only tasks judged in both
// are counted, and the page says how many were left out.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { api, type Evaluation, type EvaluationCompare } from "@/api/client";
import { Notice } from "@/components/Notice";
import { moment } from "@/lib/audit";
import { count } from "@/lib/connections";
import { figure, solverName, standingLabel } from "@/lib/evaluations";
import { usePolled } from "@/lib/usePolled";

function Mark({ solved }: { solved: boolean | null | undefined }) {
  if (solved === null || solved === undefined) return <span className="muted">Not attempted</span>;
  return <span className={`state state-${solved ? "ok" : "failed"}`}>{solved ? "Solved" : "Not solved"}</span>;
}

function Side({ workspaceId, evaluation, name }: { workspaceId: string; evaluation: Evaluation; name: string }) {
  return (
    <div>
      <dt>{name}</dt>
      <dd>
        <Link className="link" href={`/w/${workspaceId}/evaluations/${evaluation.id}`}>
          Asked for {moment(evaluation.requested_at)}
        </Link>
        <ul className="plain figures">
          {evaluation.solvers.map((solver) => (
            <li key={solver.number}>
              <span className="figure">{figure(solver)}</span> {solverName(solver)}
            </li>
          ))}
        </ul>
      </dd>
    </div>
  );
}

export default function ComparePage() {
  const { workspaceId, evaluationId, otherId } = useParams<{ workspaceId: string; evaluationId: string; otherId: string }>();
  const { state } = usePolled<EvaluationCompare>(
    `${workspaceId}/${evaluationId}/${otherId}`,
    () => api.compareEvaluations(workspaceId, evaluationId, otherId),
    () => false,
  );
  // The pair looked at: a solver of each. None until chosen; then the first pair shown the database the same way.
  const [pair, setPair] = useState<{ first: number; second: number } | null>(null);

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        There are no such two evaluations.{" "}
        <Link className="link" href={`/w/${workspaceId}/evaluations`}>
          All evaluations
        </Link>
      </Notice>
    ) : (
      <Notice title="These two cannot be compared">{state.message}</Notice>
    );
  }
  const { first, second, pairs, tasks, left_out: leftOut, same_graph: sameGraph } = state.value;
  const alike = pairs.find((p) => first.solvers[p.first]?.show === second.solvers[p.second]?.show);
  const looked = pair ?? (alike ? { first: alike.first, second: alike.second } : { first: 0, second: 0 });
  const counted = pairs.find((p) => p.first === looked.first && p.second === looked.second);
  const one = first.solvers[looked.first];
  const two = second.solvers[looked.second];

  return (
    <main className="content wide">
      <p className="small">
        <Link className="link" href={`/w/${workspaceId}/tasks/sets/${first.set_id}/versions/${first.version}`}>
          {first.set_name}, version {first.version}
        </Link>
      </p>
      <h1>Two evaluations compared</h1>
      <p className="lead">Both are of the same version, so both are of the same tasks.</p>
      <dl className="facts spaced">
        <Side workspaceId={workspaceId} evaluation={first} name="First" />
        <Side workspaceId={workspaceId} evaluation={second} name="Second" />
        <div>
          <dt>What differs besides the solvers</dt>
          <dd>
            {sameGraph
              ? "Both showed their solvers the same build of the graph."
              : "They showed their solvers different builds of the graph."}{" "}
            Each made one attempt for each task and solver, so some of the difference is chance.
          </dd>
        </div>
      </dl>

      <section className="result spaced" aria-labelledby="pair-title">
        <h2 id="pair-title">One solver of each</h2>
        <div className="field-row">
          <label className="field">
            <span className="field-label">Of the first</span>
            <select
              value={looked.first}
              onChange={(event) => setPair({ first: Number(event.target.value), second: looked.second })}
            >
              {first.solvers.map((solver) => (
                <option key={solver.number} value={solver.number}>
                  {solverName(solver)}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span className="field-label">Of the second</span>
            <select
              value={looked.second}
              onChange={(event) => setPair({ first: looked.first, second: Number(event.target.value) })}
            >
              {second.solvers.map((solver) => (
                <option key={solver.number} value={solver.number}>
                  {solverName(solver)}
                </option>
              ))}
            </select>
          </label>
        </div>
        {counted ? (
          <table className="table">
            <caption>Tasks judged in both evaluations</caption>
            <thead>
              <tr>
                <th scope="col">Solved by both</th>
                <th scope="col">By the first only</th>
                <th scope="col">By the second only</th>
                <th scope="col">By neither</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="figure">{count(counted.both)}</td>
                <td className="figure">{count(counted.first_only)}</td>
                <td className="figure">{count(counted.second_only)}</td>
                <td className="figure">{count(counted.neither)}</td>
              </tr>
            </tbody>
          </table>
        ) : null}
        <p className="muted small">
          {leftOut === 0
            ? "Every task of the version was judged in both, so none is left out."
            : `${count(leftOut)} ${leftOut === 1 ? "task was" : "tasks were"} not judged in one of the two, and ${leftOut === 1 ? "is" : "are"} left out of these counts.`}
        </p>
      </section>

      <h2>Each task</h2>
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Task</th>
            <th scope="col">First: {one ? solverName(one) : ""}</th>
            <th scope="col">Second: {two ? solverName(two) : ""}</th>
          </tr>
        </thead>
        <tbody>
          {tasks.map((task) => (
            <tr key={task.place}>
              <th scope="row">
                <span className="muted">{task.place}. </span>
                <Link className="link" href={`/w/${workspaceId}/tasks/${task.task_id}`}>
                  {task.title}
                </Link>
              </th>
              <td>
                {task.first_standing === "judged" ? (
                  <Mark solved={task.first[looked.first]} />
                ) : (
                  <span className="muted">{standingLabel(task.first_standing)}</span>
                )}
              </td>
              <td>
                {task.second_standing === "judged" ? (
                  <Mark solved={task.second[looked.second]} />
                ) : (
                  <span className="muted">{standingLabel(task.second_standing)}</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </main>
  );
}
