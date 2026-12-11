"use client";

// A connection's graph: whether there is one, the build that is under way, how
// the last build ended if it did not succeed, and what the graph holds.
//
// The graph is the latest build that succeeded. A later build that failed or
// was cancelled is shown above it and does not replace it.

import Link from "next/link";
import { useState } from "react";
import { api, ApiError, type Build, type Connection } from "@/api/client";
import { ago, buildLabel, buildState, buildUnderWay, progressLabel, tablesAndViews } from "@/lib/connections";
import { waitingSentence } from "@/lib/graph";
import { BuildReportView } from "./BuildReportView";

type Props = {
  workspaceId: string;
  connection: Connection;
  builds: Build[];
  canChange: boolean;
  reload: () => void;
};

export function BuildState({ build }: { build: Build | null | undefined }) {
  const state = buildState(build);
  const look = state === "ok" ? "ok" : state === "failed" ? "failed" : state === "none" ? "none" : "testing";
  return <span className={`state state-${look}`}>{buildLabel(build)}</span>;
}

export function GraphPanel({ workspaceId, connection, builds, canChange, reload }: Props) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const graph = connection.graph;
  const latest = connection.latest_build;
  const underWay = buildUnderWay(latest);
  // The last build, when it is not the graph and is not still going: it failed or was cancelled.
  const ended = latest && !underWay && latest.id !== graph?.id ? latest : null;
  const earlier = builds.filter((b) => b.id !== latest?.id && b.id !== graph?.id);

  async function act(what: () => Promise<unknown>) {
    setBusy(true);
    setProblem("");
    try {
      await what();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
      reload();
    }
  }

  return (
    <>
      <div className="heading">
        <h2>Graph</h2>
        {/* A build starts from choosing its tables: the scope page saves them and builds. */}
        {canChange && underWay ? (
          <button type="button" className="secondary" disabled>
            {graph ? "Build again" : "Build graph"}
          </button>
        ) : null}
        {canChange && !underWay ? (
          <Link href={`/w/${workspaceId}/connections/${connection.id}/scope`} className="secondary">
            {graph ? "Build again" : "Build graph"}
          </Link>
        ) : null}
      </div>

      {problem ? (
        <p role="alert" className="problem">
          {problem}
        </p>
      ) : null}

      {latest && underWay ? (
        <div className="result" aria-live="polite">
          <p className="result-head">
            <BuildState build={latest} />
            <span className="muted small">
              {tablesAndViews(latest.scope_tables)}, asked for {ago(latest.requested_at)}
            </span>
          </p>
          <p>{latest.cancel_requested ? "Stopping at its next step." : progressLabel(latest)}</p>
          {latest.total > 0 ? (
            <progress max={latest.total} value={latest.done} aria-label="Progress of this stage" />
          ) : null}
          {canChange ? (
            <div className="actions">
              <button
                type="button"
                className="secondary"
                disabled={busy || latest.cancel_requested}
                onClick={() => void act(() => api.cancelBuild(workspaceId, connection.id, latest.id))}
              >
                {latest.cancel_requested ? "Stopping" : "Cancel build"}
              </button>
            </div>
          ) : null}
          {graph ? <p className="muted small">The graph below stays in use until this build has finished.</p> : null}
        </div>
      ) : null}

      {ended ? (
        <div className="result">
          <p className="result-head">
            <BuildState build={ended} />
            <span className="muted small">{ago(ended.finished_at ?? ended.requested_at)}</span>
          </p>
          <p className="result-detail">{ended.detail}</p>
          {graph ? <p className="muted small">The graph below is unchanged.</p> : null}
        </div>
      ) : null}

      {graph ? (
        <div className="result">
          <p className="result-head">
            <BuildState build={graph} />
            <span className="muted small">
              {ago(graph.finished_at ?? graph.requested_at)}, from {tablesAndViews(graph.scope_tables)}. Snapshot{" "}
              {graph.snapshot}
            </span>
          </p>
          {connection.decisions_waiting > 0 ? (
            <p className="warning" role="note">
              {waitingSentence(connection.decisions_waiting)}. Build again to apply{" "}
              {connection.decisions_waiting === 1 ? "it" : "them"}.
            </p>
          ) : null}
          {connection.graph_is_of_scope === false ? (
            <p className="warning" role="note">
              The scope has changed since this graph was built. Build again to use the scope as it is now.
            </p>
          ) : null}
          <p>
            <Link className="link" href={`/w/${workspaceId}/connections/${connection.id}/graph`}>
              Open the graph
            </Link>{" "}
            to see its tables, values and joins.
          </p>
          {/* The full report is for someone who wants it; the page leads with how the connection stands. */}
          {graph.report ? (
            <details className="task">
              <summary>Details of this build</summary>
              <div className="task-body">
                <BuildReportView report={graph.report} />
              </div>
            </details>
          ) : null}
        </div>
      ) : !underWay ? (
        <p className="pending">
          No graph has been built yet.{" "}
          {connection.scope_tables === 0
            ? "Choose the tables and views to use first."
            : canChange
              ? "Building reads the chosen tables with read-only queries, within limits on their number and time, and copies the values of category and name columns into the graph kept by this installation. Values of columns marked as personal data are not copied."
              : "An editor or an owner of this workspace can build it."}
        </p>
      ) : null}

      {earlier.length > 0 ? (
        <table className="table">
          <caption>Earlier builds</caption>
          <thead>
            <tr>
              <th scope="col">When</th>
              <th scope="col">Result</th>
              <th scope="col">What was said</th>
            </tr>
          </thead>
          <tbody>
            {earlier.map((b) => (
              <tr key={b.id}>
                <td>{ago(b.finished_at ?? b.requested_at)}</td>
                <td>
                  <BuildState build={b} />
                </td>
                <td>{buildState(b) === "ok" ? `${tablesAndViews(b.scope_tables)}. Snapshot ${b.snapshot}` : b.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </>
  );
}
