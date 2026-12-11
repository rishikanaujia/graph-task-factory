"use client";

// A workspace's home page (slice R10): where the workspace stands, in figures,
// and the next step from a database to measured tasks; then each section.
//
// Every figure comes from a route that already exists, asked once: the
// connections, the tasks (one row: the list carries the counts), the runs and
// the evaluations. A figure whose route did not answer is "unknown", never 0.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api, type Connection, type Evaluation, type Run, type TaskList } from "@/api/client";
import { RunsTable } from "@/components/runs/RunsTable";
import { useSession } from "@/components/session";
import { count } from "@/lib/connections";
import { runUnderWay } from "@/lib/runs";
import { roleMeans, SECTIONS } from "@/lib/sections";

/** undefined while the API has not answered; null when it could not be read. */
type Loaded<T> = T | null | undefined;

/** How many recent runs the home page lists. */
const RECENT_RUNS = 5;

function useLoaded<T>(load: () => Promise<T>, ready: boolean, key: string): Loaded<T> {
  const [value, setValue] = useState<Loaded<T>>(undefined);
  useEffect(() => {
    if (!ready) return;
    let current = true;
    load().then(
      (found) => current && setValue(found),
      () => current && setValue(null),
    );
    return () => {
      current = false;
    };
    // `load` is made afresh each render; the key says when it asks something new.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, key]);
  return value;
}

export default function Home() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const workspace = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId) : undefined;
  const member = workspace !== undefined;

  const connections = useLoaded<Connection[]>(() => api.connections(workspaceId), member, workspaceId);
  const tasks = useLoaded<TaskList>(() => api.tasks(workspaceId, { limit: 1 }), member, workspaceId);
  const runs = useLoaded<Run[]>(() => api.workspaceRuns(workspaceId), member, workspaceId);
  const evaluations = useLoaded<Evaluation[]>(() => api.evaluations(workspaceId), member, workspaceId);

  if (!workspace) return null;
  const base = `/w/${workspace.id}`;
  const withGraph = connections ? connections.filter((c) => c.graph !== null) : connections;
  const steps = nextSteps(base, connections, withGraph, runs, tasks);
  const next = steps.find((step) => !step.done);
  const canChange = workspace.role !== "viewer";

  return (
    <main className="content">
      <div className="hero">
        <div>
          <span className="eyebrow">Workspace</span>
          <h1>{workspace.name}</h1>
          <p className="lead">
            {connections ? `${connectedSentence(connections.length)} ` : ""}
            {roleMeans(workspace.role)}
          </p>
        </div>
        {canChange && next ? (
          <Link className="primary" href={next.href}>
            {next.action}
          </Link>
        ) : null}
      </div>

      <div className="tiles">
        <Tile
          href={`${base}/connections`}
          label="Connections"
          figure={connections?.length}
          known={connections}
          sub={withGraph ? `${count(withGraph.length)} with a graph` : undefined}
        />
        <Tile
          href={`${base}/tasks`}
          label="Accepted tasks"
          figure={tasks?.total}
          known={tasks}
          sub={tasks ? `${count(tasks.counts.approved)} approved · ${count(tasks.counts.waiting)} waiting for review` : undefined}
        />
        <Tile
          href={`${base}/runs`}
          label="Runs"
          figure={runs?.length}
          known={runs}
          sub={runs ? `${count(runs.filter((r) => runUnderWay(r)).length)} under way` : undefined}
        />
        <Tile
          href={`${base}/evaluations`}
          label="Evaluations"
          figure={evaluations?.length}
          known={evaluations}
          sub={evaluations ? `${count(evaluations.filter((e) => e.status === "finished").length)} finished` : undefined}
        />
      </div>

      <div className="panels">
        <section className="panel" aria-labelledby="recent-runs">
          <div className="panel-head">
            <h2 id="recent-runs">Recent runs</h2>
            <Link className="link small" href={`${base}/runs`}>
              All runs
            </Link>
          </div>
          {runs && runs.length > 0 ? (
            <RunsTable workspaceId={workspace.id} runs={runs.slice(0, RECENT_RUNS)} withConnection />
          ) : (
            <p className="panel-body muted">
              {runs === undefined ? "Loading" : runs === null ? "The runs could not be read." : "No run has been started yet."}
            </p>
          )}
        </section>

        <div className="stack">
          <section className="panel" aria-labelledby="review">
            <div className="panel-head">
              <h2 id="review">Review</h2>
              <Link className="link small" href={`${base}/tasks`}>
                Tasks
              </Link>
            </div>
            <div className="panel-body">
              <Review tasks={tasks} />
            </div>
          </section>

          <section className="panel" aria-labelledby="steps">
            <div className="panel-head">
              <h2 id="steps">From a database to measured tasks</h2>
            </div>
            <ol className="steps panel-body">
              {steps.map((step, place) => (
                <li
                  key={step.title}
                  className={`step${step.done ? " step-done" : ""}${step === next ? " step-next" : ""}`}
                >
                  <span className="step-mark" aria-hidden="true">
                    {step.done ? "✓" : place + 1}
                  </span>
                  <span className="step-text">
                    <Link className="step-title" href={step.href}>
                      {step.title}
                    </Link>
                    <span className="muted small">{step.done ? "Done." : step.about}</span>
                  </span>
                </li>
              ))}
            </ol>
          </section>
        </div>
      </div>

      <h2>Sections</h2>
      <ul className="cards">
        {SECTIONS.map((section) => (
          <li key={section.slug}>
            <Link href={`${base}/${section.slug}`} className="card-link">
              <span className="card-title">{section.label}</span>
              <span className="card-about">{section.about}</span>
              {section.arrives ? <span className="card-when">Arrives with {section.arrives}</span> : null}
            </Link>
          </li>
        ))}
      </ul>
    </main>
  );
}

function Tile({
  href,
  label,
  figure,
  known,
  sub,
}: {
  href: string;
  label: string;
  figure: number | undefined;
  known: unknown;
  sub?: string;
}) {
  return (
    <Link className="tile" href={href}>
      <span className="tile-label">{label}</span>
      {figure === undefined ? (
        <span className="tile-figure unknown">{known === null ? "unknown" : "…"}</span>
      ) : (
        <span className="tile-figure">{count(figure)}</span>
      )}
      <span className="tile-sub">{sub ?? (known === null ? "Could not be read." : " ")}</span>
    </Link>
  );
}

/** Review as one bar, approved, waiting and rejected, with the numbers written beside it. */
function Review({ tasks }: { tasks: Loaded<TaskList> }) {
  if (tasks === undefined) return <p className="muted">Loading</p>;
  if (tasks === null) return <p className="muted">The tasks could not be read.</p>;
  const { approved, waiting, rejected } = tasks.counts;
  const all = approved + waiting + rejected;
  if (all === 0) return <p className="muted">{"No task has been accepted yet. A run's accepted tasks wait here for a person's review."}</p>;
  const parts: [string, number, string][] = [
    ["approved", approved, "Approved"],
    ["waiting", waiting, "Waiting"],
    ["rejected", rejected, "Rejected"],
  ];
  return (
    <>
      <div className="meter" aria-hidden="true">
        {parts.map(([kind, n]) =>
          n > 0 ? <span key={kind} className={`meter-${kind}`} style={{ width: `${(100 * n) / all}%` }} /> : null,
        )}
      </div>
      <ul className="meter-key">
        {parts.map(([kind, n, label]) => (
          <li key={kind}>
            <span className={`dot meter-${kind}`} aria-hidden="true" />
            {label} <strong>{count(n)}</strong>
          </li>
        ))}
      </ul>
      {tasks.data_counts.stale > 0 ? (
        <p className="warning spaced">
          {tasks.data_counts.stale === 1
            ? "One task is stale: its reference SQL no longer returns its recorded result."
            : `${count(tasks.data_counts.stale)} tasks are stale: their reference SQL no longer returns their recorded result.`}
        </p>
      ) : null}
      <p className="muted small spaced">Approved means a person approved it, not that it is correct.</p>
    </>
  );
}

type Step = { title: string; about: string; action: string; href: string; done: boolean };

/** The steps from a database to measured tasks, each done only when a figure that was read says so. */
function nextSteps(
  base: string,
  connections: Loaded<Connection[]>,
  withGraph: Loaded<Connection[]>,
  runs: Loaded<Run[]>,
  tasks: Loaded<TaskList>,
): Step[] {
  // With one connection, a step goes straight to it; with several, to the list to choose from.
  const only = connections && connections.length === 1 ? connections[0] : undefined;
  const graphed = withGraph && withGraph.length === 1 ? withGraph[0] : undefined;
  return [
    {
      title: "Add a connection",
      about: "A database, with an account that can only read.",
      action: "Add a connection",
      href: `${base}/connections/new`,
      done: !!connections && connections.length > 0,
    },
    {
      title: "Build its graph",
      about: "Tables, columns, stored values and joins, read from the database.",
      action: "Build a graph",
      href: only ? `${base}/connections/${only.id}` : `${base}/connections`,
      done: !!withGraph && withGraph.length > 0,
    },
    {
      title: "Start a run",
      about: "Models write tasks from the graph; only those that pass the checks are kept.",
      action: "Start a run",
      href: graphed ? `${base}/connections/${graphed.id}/runs/new` : `${base}/connections`,
      done: !!runs && runs.length > 0,
    },
    {
      title: "Review its tasks",
      about: "Approve or reject each accepted task.",
      action: "Review tasks",
      href: `${base}/tasks`,
      done: !!tasks && tasks.total > 0 && tasks.counts.waiting === 0,
    },
  ];
}

function connectedSentence(count: number): string {
  if (count === 0) return "No database is connected yet.";
  return count === 1 ? "One database is connected." : `${count} databases are connected.`;
}
