"use client";

// Checking a connection's tasks again: when they were last checked and what
// was found, and "Check again". A check runs each task's reference SQL on the
// database as it is now; it asks no model. While one is under way the panel
// follows it, and says when it is done so that the page around it reads the
// tasks again.

import { useEffect, useRef, useState } from "react";
import { api, ApiError, type DataCheckList } from "@/api/client";
import { ago } from "@/lib/connections";
import { checkAskedBy, checkSays, checkUnderWay } from "@/lib/dataChecks";
import { usePolled } from "@/lib/usePolled";

export function DataChecks({
  workspaceId,
  connectionId,
  canChange,
  label = "Check again",
  onDone,
}: {
  workspaceId: string;
  connectionId: string;
  canChange: boolean;
  label?: string;
  /** Called when a check that was under way has ended: the tasks' standings may have changed. */
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const { state, reload } = usePolled<DataCheckList>(
    `${workspaceId}/${connectionId}/data-checks`,
    () => api.dataChecks(workspaceId, connectionId),
    (found) => found.checks.some(checkUnderWay),
  );
  const underWay = state.status === "ready" && state.value.checks.some(checkUnderWay);
  const was = useRef(false);
  useEffect(() => {
    if (was.current && !underWay) onDone();
    was.current = underWay;
  }, [underWay, onDone]);

  if (state.status === "loading") return null;
  if (state.status === "failed") {
    return <p className="pending">Whether the tasks were checked could not be read: {state.message}</p>;
  }
  const found = state.value;
  const latest = found.checks[0];

  async function start() {
    setBusy(true);
    setProblem("");
    try {
      await api.startDataCheck(workspaceId, connectionId);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
      reload();
    }
  }

  return (
    <section className="result spaced" aria-labelledby="data-checks-title" aria-live="polite">
      <h2 id="data-checks-title">Do the tasks still answer?</h2>
      <p>
        {latest ? (
          <>
            <strong>{checkSays(latest)}</strong>{" "}
            <span className="muted small">
              {checkUnderWay(latest) ? "Asked for" : "Checked"} {ago(latest.finished_at ?? latest.requested_at)},{" "}
              {checkAskedBy(latest)}.{latest.task_id ? " It was of one task, from that task's page." : ""}
            </span>
          </>
        ) : (
          "No check has been made of this connection's tasks."
        )}
      </p>
      <p className="muted small">
        A check runs each task&apos;s reference SQL on the database as it is now and compares what comes back with the
        result the task was validated with. It asks no model. It shows that the SQL returns the same result, as of
        when it ran; it does not show that a task is still a good one.
      </p>
      {problem ? (
        <p role="alert" className="problem">
          {problem}
        </p>
      ) : null}
      {canChange ? (
        <div className="actions">
          <button type="button" className="secondary" disabled={busy || !found.can_start} onClick={() => void start()}>
            {underWay ? "Checking" : label}
          </button>
          {!found.can_start && !underWay && found.reason ? <span className="muted small">{found.reason}</span> : null}
        </div>
      ) : null}
    </section>
  );
}
