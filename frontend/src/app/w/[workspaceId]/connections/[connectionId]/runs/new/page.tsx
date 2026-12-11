"use client";

// Starting a run: what to ask for, and, before anything is sent, what will be
// sent to which model. When a run may not start, the reason and the way to
// mend it stand where the button would.
//
// Difficulty is not offered: it is read from each task once it is drawn, and
// the run reports it. A choice that does nothing is not shown.

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type ModelOffer, type RunReadiness, type RunRole } from "@/api/client";
import { MonthCost } from "@/components/cost/MonthCost";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { count } from "@/lib/connections";
import { mendLink, ROLE_RECEIVES, roleLabel, SHAPES, type ShapeName, whereItGoes } from "@/lib/runs";
import { usePolled } from "@/lib/usePolled";

type Loaded = { readiness: RunReadiness; name: string; offers: ModelOffer[] };

export default function StartRun() {
  const { workspaceId, connectionId } = useParams<{ workspaceId: string; connectionId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;

  const { state } = usePolled<Loaded>(
    `${workspaceId}/${connectionId}/readiness`,
    async () => {
      const [readiness, found, models] = await Promise.all([
        api.runReadiness(workspaceId, connectionId),
        api.connection(workspaceId, connectionId),
        api.modelSettings(workspaceId),
      ]);
      return { readiness, name: found.name, offers: models.offers };
    },
    () => false,
  );

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">There is no such connection.</Notice>
    ) : (
      <Notice title="This could not be read">{state.message}</Notice>
    );
  }
  return (
    <Form
      loaded={state.value}
      workspaceId={workspaceId}
      connectionId={connectionId}
      canChange={role === "owner" || role === "editor"}
    />
  );
}

/** A model as one value for a select: its provider and its name. Empty is "as the workspace has it". */
function modelKey(provider: string, model: string): string {
  return `${provider}\n${model}`;
}

/** A role's model before this run changes it, and whose choice it is. */
function asItStands(role: RunRole | undefined): string {
  if (!role?.model) return "None set";
  return `${role.model} (${role.chosen ? "the workspace's" : "the installation's"})`;
}

type FormProps = { loaded: Loaded; workspaceId: string; connectionId: string; canChange: boolean };

// The form begins with the workspace's defaults, which are known only once they are read: so it is a
// component of its own, made when they are.
function Form({ loaded, workspaceId, connectionId, canChange }: FormProps) {
  const { readiness, name, offers } = loaded;
  const router = useRouter();
  const connection = `/w/${workspaceId}/connections/${connectionId}`;
  const [tasks, setTasks] = useState(String(readiness.defaults.count));
  const [shapes, setShapes] = useState<ShapeName[]>(readiness.defaults.shapes);
  const [maxJoins, setMaxJoins] = useState(String(readiness.defaults.max_joins));
  const [repairs, setRepairs] = useState(String(readiness.defaults.repairs));
  const [seed, setSeed] = useState("");
  // The roles this run does with another model than the workspace's, each as a provider and a model.
  const [own, setOwn] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  const local = new Set(offers.filter((o) => o.local).map((o) => o.provider));
  // With everything kept on the installation, only local models are offered for a run.
  const choosable = offers.filter((o) => o.models.length > 0 && (!readiness.local_only || o.local));
  /** Each role as this run would do it: the workspace's model, or the one chosen here. */
  const roles = readiness.roles.map((r) => {
    const [provider, model] = (own[r.role] ?? "").split("\n");
    return provider && model ? { ...r, provider, model, local: local.has(provider), chosen: true } : r;
  });

  const graph = readiness.graph;
  const wanted = Number(tasks);
  const seedGiven = seed.trim() !== "";
  const invalid =
    !Number.isInteger(wanted) || wanted < 1 || wanted > readiness.max_tasks
      ? `Ask for between 1 and ${count(readiness.max_tasks)} tasks.`
      : shapes.length === 0
        ? "Choose at least one shape."
        : seedGiven && !/^\d{1,10}$/.test(seed.trim())
          ? "A seed is a whole number."
          : "";
  const mend = mendLink(readiness.code, workspaceId, connectionId);

  async function start(event: React.FormEvent) {
    event.preventDefault();
    if (invalid) {
      setProblem(invalid);
      return;
    }
    setBusy(true);
    setProblem("");
    try {
      const run = await api.startRun(workspaceId, connectionId, {
        count: wanted,
        shapes,
        max_joins: Number(maxJoins),
        repairs: Number(repairs),
        seed: seedGiven ? Number(seed.trim()) : null,
        models: Object.fromEntries(
          Object.entries(own)
            .filter(([, value]) => value)
            .map(([role, value]) => [role, { provider: value.split("\n")[0]!, model: value.split("\n")[1]! }]),
        ),
      });
      router.push(`${connection}/runs/${run.id}`);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      setBusy(false);
    }
  }

  return (
    <main className="content wide">
      <p className="small">
        <Link className="link" href={connection}>
          {name}
        </Link>
      </p>
      <h1>Start a run</h1>
      <p className="lead">
        A run draws task outlines from this connection&apos;s graph, has models word them and write their SQL, and
        keeps only the tasks that pass every check against the database.
      </p>
      <MonthCost workspaceId={workspaceId} />
      {!readiness.can_start ? (
        // Said first: nobody should fill the form in to learn at its end that it cannot be sent.
        <p className="warning spaced" role="note">
          A run cannot start now. {readiness.reason}{" "}
          {mend ? (
            <Link className="link" href={mend.href}>
              {mend.label}
            </Link>
          ) : null}
        </p>
      ) : null}

      <form className="form run-form" onSubmit={(event) => void start(event)} noValidate>
        <div className="run-fields">
          <label className="field field-short">
            <span className="field-label">Tasks to propose</span>
            <input
              inputMode="numeric"
              value={tasks}
              onChange={(event) => setTasks(event.target.value)}
              aria-describedby="tasks-hint"
            />
          </label>
          <p className="field-hint" id="tasks-hint">
            At most {count(readiness.max_tasks)} in one run. Not every proposal becomes an accepted task.
          </p>

          <fieldset className="field">
            <legend className="field-label">Shapes</legend>
            {SHAPES.map((shape) => (
              <label className="check" key={shape.value}>
                <input
                  type="checkbox"
                  checked={shapes.includes(shape.value)}
                  onChange={(event) =>
                    setShapes((was) =>
                      event.target.checked ? [...was, shape.value] : was.filter((s) => s !== shape.value),
                    )
                  }
                />
                <span>
                  {shape.label}
                  <span className="muted">: {shape.about}</span>
                </span>
              </label>
            ))}
          </fieldset>

          <div className="field-row">
            <label className="field field-short">
              <span className="field-label">Most joins in a task</span>
              <select value={maxJoins} onChange={(event) => setMaxJoins(event.target.value)}>
                {["0", "1", "2", "3"].map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </select>
            </label>
            <label className="field field-short">
              <span className="field-label">Repairs allowed</span>
              <select value={repairs} onChange={(event) => setRepairs(event.target.value)} aria-describedby="repairs-hint">
                {["0", "1", "2", "3"].map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </select>
            </label>
          </div>
          <p className="field-hint" id="repairs-hint">
            A task the checks refuse goes back to the author this many times, with the reason. A task the solvers
            could not agree on is never sent back: rewording until they agree would fit the task to them.
          </p>

          <label className="field field-short">
            <span className="field-label">Seed (optional)</span>
            <input inputMode="numeric" value={seed} onChange={(event) => setSeed(event.target.value)} aria-describedby="seed-hint" />
          </label>
          <p className="field-hint" id="seed-hint">
            The same graph, choices and seed draw the same outlines. Left empty, one is chosen and recorded.
          </p>

          <section aria-labelledby="sent-title" className="result">
            <h2 id="sent-title">What this run sends, and where</h2>
            {graph ? (
              <p>
                The graph (snapshot {graph.snapshot ?? "unknown"}) has {count(graph.tables)} tables and views,{" "}
                {count(graph.columns)} columns and {count(graph.values)} stored values that a model can be shown.
              </p>
            ) : (
              <p className="muted">There is no graph, so nothing can be sent.</p>
            )}
            {readiness.roles.length > 0 ? (
              <table className="table compact sent">
                <thead>
                  <tr>
                    <th scope="col">Role</th>
                    <th scope="col">Model</th>
                    <th scope="col">Its prompts</th>
                    <th scope="col">What it is sent</th>
                  </tr>
                </thead>
                <tbody>
                  {roles.map((r) => (
                    <tr key={r.role}>
                      <th scope="row">{roleLabel(r.role)}</th>
                      <td>
                        {canChange && readiness.can_start && choosable.length > 0 ? (
                          <select
                            aria-label={`Model for the ${r.role}, for this run`}
                            value={own[r.role] ?? ""}
                            onChange={(event) => setOwn((was) => ({ ...was, [r.role]: event.target.value }))}
                          >
                            <option value="">{asItStands(readiness.roles.find((w) => w.role === r.role))}</option>
                            {choosable.map((o) => (
                              <optgroup key={o.provider} label={o.local ? "Local model server" : "Model gateway"}>
                                {o.models.map((model) => (
                                  <option key={model} value={modelKey(o.provider, model)}>
                                    {model}
                                  </option>
                                ))}
                              </optgroup>
                            ))}
                          </select>
                        ) : (
                          <>
                            {r.model || "None set"}
                            <span className="muted small cell-sub">{r.provider}</span>
                          </>
                        )}
                      </td>
                      <td>{whereItGoes(r)}</td>
                      <td>{ROLE_RECEIVES[r.role] ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="muted">Which models a run would use is not known: no runner has reported them.</p>
            )}
            {canChange && readiness.can_start && choosable.length > 0 ? (
              <p className="muted small">
                A model chosen here is for this run only. An owner sets the workspace&apos;s own in Settings, Models{readiness.local_only ? "; this workspace keeps everything on this installation, so only local models are offered" : ""}.
              </p>
            ) : null}
            {roles.some((r) => r.local === false) ? (
              <p className="warning" role="note">
                At least one role&apos;s prompts leave this installation: table and column names and stored values
                from this database are sent to the model gateway.
              </p>
            ) : null}
            <ul className="sent-never">
              <li>
                <strong>Never sent:</strong> the values of columns marked as personal data or excluded
                {graph ? ` (${count(graph.personal_columns)} marked in this graph)` : ""}. They are not in the graph.
              </li>
              <li>
                {readiness.names_kept
                  ? "The names of columns marked as personal data are kept from every model too, and no task joins on one."
                  : "The names of columns marked as personal data are sent, so that a join on one can be written. An owner can change that in the workspace's settings."}
              </li>
              <li>
                <strong>Never sent:</strong> rows of results. Each task&apos;s SQL is run on the database with read-only
                queries, and what it returns stays on this installation.
              </li>
            </ul>
          </section>

        </div>
        {/* What is asked for, said in one place that stays in view, with the button that sends it. */}
        <aside className="run-summary" aria-labelledby="summary-title">
          <h2 id="summary-title">This run</h2>
          <dl className="summary-list">
            <div>
              <dt>Tasks to propose</dt>
              <dd>{Number.isInteger(wanted) && wanted > 0 ? count(wanted) : "Not given"}</dd>
            </div>
            <div>
              <dt>Shapes</dt>
              <dd>
                {shapes.length === 0
                  ? "None chosen"
                  : SHAPES.filter((s) => shapes.includes(s.value))
                      .map((s) => s.label)
                      .join(", ")}
              </dd>
            </div>
            <div>
              <dt>Joins</dt>
              <dd>At most {maxJoins}</dd>
            </div>
            <div>
              <dt>Repairs</dt>
              <dd>{repairs}</dd>
            </div>
            <div>
              <dt>Seed</dt>
              <dd>{seedGiven ? seed.trim() : "Chosen when it starts"}</dd>
            </div>
            <div>
              <dt>Prompts</dt>
              <dd>
                {roles.length === 0
                  ? "Not known"
                  : roles.some((r) => r.local === false)
                    ? "Some leave this installation"
                    : roles.every((r) => r.local === true)
                      ? "All stay on this installation"
                      : "Not known for every role"}
              </dd>
            </div>
          </dl>
          {problem ? (
            <p role="alert" className="problem">
              {problem}
            </p>
          ) : null}

          {!readiness.can_start ? (
            <p className="muted small">A run cannot start now, for the reason at the top of this page.</p>
          ) : canChange ? (
            <div className="actions">
              <button type="submit" className="primary" disabled={busy}>
                {busy ? "Starting" : "Start run"}
              </button>
              <Link href={connection} className="secondary">
                Cancel
              </Link>
            </div>
          ) : (
            <p className="pending">An editor or an owner of this workspace can start a run.</p>
          )}
        </aside>
      </form>
    </main>
  );
}
