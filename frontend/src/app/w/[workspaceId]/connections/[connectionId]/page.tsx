"use client";

// One connection: where it goes, how its latest test ended, its earlier tests,
// and, for an editor, testing it again, changing it and deleting it.
//
// Deleting asks for the connection's name to be typed: its graph goes with it,
// and from later slices its tasks, and that is not something to do with one
// press.

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type Build, type Connection, type ConnectionTest } from "@/api/client";
import { GraphPanel } from "@/components/connections/GraphPanel";
import { RunsPanel } from "@/components/connections/RunsPanel";
import { TestResult } from "@/components/connections/TestResult";
import { TestState } from "@/components/connections/TestState";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import {
  ago,
  buildLabel,
  buildUnderWay,
  nextStep,
  tablesAndViews,
  testLabel,
  testState,
  typeLabel,
  type NextStep,
} from "@/lib/connections";
import { usePolled } from "@/lib/usePolled";

type Loaded = { connection: Connection; tests: ConnectionTest[]; builds: Build[] };

export default function ConnectionPage() {
  const { workspaceId, connectionId } = useParams<{ workspaceId: string; connectionId: string }>();
  const { session } = useSession();
  const router = useRouter();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const base = `/w/${workspaceId}/connections`;

  const { state, reload } = usePolled<Loaded>(
    `${workspaceId}/${connectionId}`,
    async () => {
      const [connection, tests, builds] = await Promise.all([
        api.connection(workspaceId, connectionId),
        api.connectionTests(workspaceId, connectionId),
        api.builds(workspaceId, connectionId),
      ]);
      return { connection, tests, builds };
    },
    // Asked about again while a test or a build is under way.
    (loaded) =>
      testState(loaded.connection.latest_test) === "testing" || buildUnderWay(loaded.connection.latest_build),
  );
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [typed, setTyped] = useState("");

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        There is no such connection.{" "}
        <Link className="link" href={base}>
          All connections
        </Link>
      </Notice>
    ) : (
      <Notice title="The connection could not be read">{state.message}</Notice>
    );
  }

  const { connection, tests, builds } = state.value;
  const latest = connection.latest_test;
  const testing = testState(latest) === "testing";
  const earlier = tests.filter((t) => t.id !== latest?.id);
  const next = nextStep(connection);
  const building = buildUnderWay(connection.latest_build);
  const order: NextStep[] = ["test", "scope", "build", "run"];
  // A step before the next one is done; the next one is where the person is; the rest wait.
  const stage = (step: NextStep) =>
    order.indexOf(step) < order.indexOf(next) ? "done" : step === next ? "current" : "todo";
  const strip: { step: NextStep; title: string; said: string }[] = [
    { step: "test", title: "Tested", said: testLabel(latest) },
    {
      step: "scope",
      title: "Scope",
      said: connection.scope_tables === 0 ? "Nothing chosen" : tablesAndViews(connection.scope_tables),
    },
    { step: "build", title: "Graph", said: buildLabel(connection.latest_build) },
    { step: "run", title: "Runs", said: connection.graph ? "Ready to start" : "Needs a graph" },
  ];

  async function act(what: () => Promise<unknown>, then: () => void) {
    setBusy(true);
    setProblem("");
    try {
      await what();
      then();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      // A test that could not be started is still recorded; show it.
      reload();
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="content">
      <p className="small">
        <Link className="link" href={base}>
          Connections
        </Link>
      </p>
      <div className="heading">
        <h1>{connection.name}</h1>
        {canChange ? (
          <div className="actions">
            <Link href={`${base}/${connection.id}/edit`} className="secondary">
              Change
            </Link>
            {/* Testing is the page's first action only while the connection is not known to answer. */}
            <button
              type="button"
              className={next === "test" ? "primary" : "secondary"}
              disabled={busy || testing}
              onClick={() => void act(() => api.testConnection(workspaceId, connection.id), reload)}
            >
              {testing ? "Testing" : "Test again"}
            </button>
            {next === "scope" ? (
              <Link href={`${base}/${connection.id}/scope`} className="primary">
                Choose tables
              </Link>
            ) : null}
            {next === "build" ? (
              <button
                type="button"
                className="primary"
                disabled={busy || building}
                onClick={() => void act(() => api.startBuild(workspaceId, connection.id), reload)}
              >
                {building ? "Building the graph" : "Build the graph"}
              </button>
            ) : null}
            {next === "run" ? (
              <Link href={`${base}/${connection.id}/runs/new`} className="primary">
                Start a run
              </Link>
            ) : null}
          </div>
        ) : null}
      </div>

      <ol className="steps-strip" aria-label="On the way to tasks">
        {strip.map((s, n) => (
          <li key={s.step} className={`strip-step ${stage(s.step)}`} aria-current={s.step === next ? "step" : undefined}>
            <span className="strip-number" aria-hidden="true">
              {stage(s.step) === "done" ? "✓" : n + 1}
            </span>
            <span>
              <span className="strip-title">{s.title}</span>
              <span className="strip-said">{s.said}</span>
            </span>
          </li>
        ))}
      </ol>

      <dl className="facts spaced">
        <div>
          <dt>Type</dt>
          <dd>{typeLabel(connection.type)}</dd>
        </div>
        <div>
          <dt>Host</dt>
          <dd>
            {connection.host}:{connection.port}
          </dd>
        </div>
        <div>
          <dt>Database</dt>
          <dd>{connection.database}</dd>
        </div>
        {connection.type === "postgresql" ? (
          <div>
            <dt>Schema</dt>
            <dd>{connection.schema_name || "The database's default"}</dd>
          </div>
        ) : null}
        <div>
          <dt>Account</dt>
          <dd>{connection.account}</dd>
        </div>
        <div>
          <dt>Password</dt>
          <dd>Stored sealed. It is never shown.</dd>
        </div>
        <div>
          <dt>Encryption</dt>
          <dd>{connection.encrypted ? "Asked for" : "Turned off"}</dd>
        </div>
      </dl>

      {problem ? (
        <p role="alert" className="problem spaced">
          {problem}
        </p>
      ) : null}

      <h2>Scope</h2>
      <p>
        {connection.scope_tables === 0
          ? "No table or view has been chosen yet."
          : `${tablesAndViews(connection.scope_tables)} chosen for this workspace to use.`}{" "}
        <Link className="link" href={`${base}/${connection.id}/scope`}>
          {canChange ? "Choose tables and views" : "See what is chosen"}
        </Link>
      </p>

      <GraphPanel
        workspaceId={workspaceId}
        connection={connection}
        builds={builds}
        canChange={canChange}
        reload={reload}
      />

      <RunsPanel
        workspaceId={workspaceId}
        connectionId={connection.id}
        hasGraph={connection.graph !== null && connection.graph !== undefined}
        canChange={canChange}
      />

      <h2>Latest test</h2>
      {latest ? <TestResult test={latest} /> : <p className="pending">This connection has not been tested.</p>}

      {earlier.length > 0 ? (
        <>
          <h2>Earlier tests</h2>
          <table className="table">
            <thead>
              <tr>
                <th scope="col">When</th>
                <th scope="col">Result</th>
                <th scope="col">What was said</th>
              </tr>
            </thead>
            <tbody>
              {earlier.map((t) => (
                <tr key={t.id}>
                  <td>{ago(t.finished_at ?? t.requested_at)}</td>
                  <td>
                    <TestState test={t} />
                  </td>
                  <td>{t.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}

      {canChange ? (
        <section className="danger-zone" aria-labelledby="delete-title">
          <h2 id="delete-title">Delete this connection</h2>
          <p>
            Its stored password, its tests, its scope, its graph, its runs and their tasks are deleted with it. This
            cannot be undone.
          </p>
          {deleting ? (
            <form
              className="form"
              onSubmit={(event) => {
                event.preventDefault();
                void act(
                  () => api.deleteConnection(workspaceId, connection.id),
                  () => router.push(base),
                );
              }}
            >
              <label className="field">
                <span className="field-label">Type the connection&apos;s name, {connection.name}, to delete it</span>
                <input autoFocus value={typed} onChange={(event) => setTyped(event.target.value)} />
              </label>
              <div className="actions">
                <button type="submit" className="danger" disabled={busy || typed !== connection.name}>
                  Delete connection
                </button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => {
                    setDeleting(false);
                    setTyped("");
                  }}
                >
                  Cancel
                </button>
              </div>
            </form>
          ) : (
            <button type="button" className="secondary destructive" onClick={() => setDeleting(true)}>
              Delete
            </button>
          )}
        </section>
      ) : null}
    </main>
  );
}
