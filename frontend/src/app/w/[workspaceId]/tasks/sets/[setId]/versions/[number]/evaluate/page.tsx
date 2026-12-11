"use client";

// Starting an evaluation of a frozen version: which solvers to give it to.
// A solver is a way of showing the database and a model that writes the SQL.
// Before it starts the page says how many attempts will be made, and what
// stops it starting.

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type EvaluationForm, type EvaluationSolverChoice } from "@/api/client";
import { MonthCost } from "@/components/cost/MonthCost";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { count } from "@/lib/connections";
import { wayAbout, wayLabel } from "@/lib/evaluations";
import { usePolled } from "@/lib/usePolled";

// A provider and a model as one choice in a list. Neither holds a line break.
const BETWEEN = "\n";

export default function EvaluatePage() {
  const { workspaceId, setId, number } = useParams<{ workspaceId: string; setId: string; number: string }>();
  const { session } = useSession();
  const router = useRouter();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const version = `/w/${workspaceId}/tasks/sets/${setId}/versions/${number}`;
  const { state } = usePolled<EvaluationForm>(
    `${workspaceId}/${setId}/${number}`,
    () => api.evaluationForm(workspaceId, setId, number),
    () => false,
  );
  // None until the person changes something: until then the form shows what the server said to start with.
  const [chosen, setChosen] = useState<EvaluationSolverChoice[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        There is no such version.{" "}
        <Link className="link" href={`/w/${workspaceId}/tasks/sets`}>
          All task sets
        </Link>
      </Notice>
    ) : (
      <Notice title="The form could not be read">{state.message}</Notice>
    );
  }
  const form = state.value;
  const solvers = chosen ?? form.solvers;
  const offered = form.offers.filter((o) => !o.problem && o.models.length > 0 && (o.local || !form.local_only));
  const first = offered[0];
  const twice = solvers.some((s, n) =>
    solvers.some((o, m) => m < n && o.show === s.show && o.provider === s.provider && o.model === s.model),
  );

  function change(index: number, with_: Partial<EvaluationSolverChoice>) {
    setChosen(solvers.map((s, n) => (n === index ? { ...s, ...with_ } : s)));
  }

  async function start(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      const made = await api.startEvaluation(workspaceId, setId, number, solvers);
      router.push(`/w/${workspaceId}/evaluations/${made.id}`);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      setBusy(false);
    }
  }

  return (
    <main className="content">
      <p className="small">
        <Link className="link" href={version}>
          Version {number}
        </Link>
      </p>
      <h1>Evaluate this version</h1>
      <p className="lead">
        Each solver is given every task&apos;s question and nothing else of the task. It writes SQL, the SQL is
        run read-only, and the task is solved when it returns the expected result.
      </p>
      <MonthCost workspaceId={workspaceId} />
      {!form.can_start ? (
        <div className="warning" role="note">
          <strong>An evaluation cannot start now.</strong> {form.reason}
        </div>
      ) : null}
      {form.local_only ? (
        <p className="muted small">
          This workspace keeps everything on this installation, so only models that run here are offered.
        </p>
      ) : null}

      <form className="form" onSubmit={(event) => void start(event)}>
        <h2>Solvers</h2>
        {solvers.length === 0 ? <p className="pending">No solver is chosen. Add one.</p> : null}
        {solvers.map((solver, index) => (
          <fieldset key={index} className="solver-choice">
            <legend>Solver {index + 1}</legend>
            <div className="field-row">
              <label className="field">
                <span className="field-label">Shown the database as</span>
                <select
                  value={solver.show}
                  disabled={!canChange}
                  onChange={(event) => change(index, { show: event.target.value })}
                >
                  {form.ways.map((way) => (
                    <option key={way} value={way}>
                      {wayLabel(way)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span className="field-label">Model</span>
                <select
                  value={`${solver.provider}${BETWEEN}${solver.model}`}
                  disabled={!canChange}
                  onChange={(event) => {
                    const [provider, model] = event.target.value.split(BETWEEN);
                    change(index, { provider: provider ?? "", model: model ?? "" });
                  }}
                >
                  {offered.some((o) => o.provider === solver.provider && o.models.includes(solver.model)) ? null : (
                    <option value={`${solver.provider}${BETWEEN}${solver.model}`}>
                      {solver.model} ({solver.provider}), not among the models offered
                    </option>
                  )}
                  {offered.map((offer) => (
                    <optgroup key={offer.provider} label={`${offer.provider}${offer.local ? ", on this installation" : ""}`}>
                      {offer.models.map((model) => (
                        <option key={model} value={`${offer.provider}${BETWEEN}${model}`}>
                          {model}
                        </option>
                      ))}
                    </optgroup>
                  ))}
                </select>
              </label>
              {canChange ? (
                <button
                  type="button"
                  className="secondary"
                  aria-label={`Remove solver ${index + 1}`}
                  onClick={() => setChosen(solvers.filter((_, n) => n !== index))}
                >
                  Remove
                </button>
              ) : null}
            </div>
            <p className="field-hint">{wayAbout(solver.show)}.</p>
          </fieldset>
        ))}
        {canChange && solvers.length < form.max_solvers && first ? (
          <div className="actions">
            <button
              type="button"
              className="secondary"
              onClick={() =>
                setChosen([
                  ...solvers,
                  {
                    show: form.ways.at(-1) ?? "grounded",
                    provider: solvers.at(-1)?.provider ?? first.provider,
                    model: solvers.at(-1)?.model ?? first.models[0]!,
                  },
                ])
              }
            >
              Add a solver
            </button>
          </div>
        ) : null}
        {form.offers
          .filter((o) => o.problem)
          .map((o) => (
            <p key={o.provider} className="muted small">
              What {o.provider} offers is not known: {o.problem}
            </p>
          ))}

        <div className="result">
          <p>
            <strong>What will be done.</strong> The version holds {count(form.tasks)}{" "}
            {form.tasks === 1 ? "task" : "tasks"}. Each task&apos;s reference SQL is run once more first; a task
            whose data has changed since it was validated is not judged, and no solver is asked about it. Then one
            attempt for each task and solver: at most {count(form.tasks * solvers.length)} questions to a model.
          </p>
          <p className="muted small">
            The figures say how these solvers did on these tasks, one attempt each. A second evaluation of the
            same version shows how much a figure moves.
          </p>
        </div>
        {twice ? (
          <p role="alert" className="problem">
            The same solver is chosen twice. One attempt is made for each task and solver.
          </p>
        ) : null}
        {problem ? (
          <p role="alert" className="problem">
            {problem}
          </p>
        ) : null}
        {canChange ? (
          <div className="actions">
            <button
              type="submit"
              className="primary"
              disabled={busy || !form.can_start || solvers.length === 0 || twice}
            >
              Start the evaluation
            </button>
            <Link className="secondary" href={version}>
              Cancel
            </Link>
          </div>
        ) : (
          <p className="muted small">An editor or an owner of this workspace can start an evaluation.</p>
        )}
      </form>
    </main>
  );
}
