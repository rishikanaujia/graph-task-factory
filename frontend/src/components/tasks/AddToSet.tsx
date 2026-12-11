"use client";

// Adding approved tasks to a task set: a set of the tasks' own connection is
// chosen, and the tasks are added to it. All of them or none; a refusal is
// shown as the server said it.

import Link from "next/link";
import { useState } from "react";
import { api, ApiError, type TaskSetSummary } from "@/api/client";
import { usePolled } from "@/lib/usePolled";

type Props = {
  workspaceId: string;
  connectionId: string;
  taskIds: string[];
  /** Sets not to offer: the ones that already hold the task. */
  alreadyIn?: string[];
  onAdded: () => void;
};

export function AddToSet({ workspaceId, connectionId, taskIds, alreadyIn = [], onAdded }: Props) {
  const { state } = usePolled<TaskSetSummary[]>(workspaceId, () => api.taskSets(workspaceId), () => false);
  const [chosen, setChosen] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [said, setSaid] = useState("");

  if (state.status !== "ready") return null;
  const offered = state.value.filter((s) => s.connection_id === connectionId && !alreadyIn.includes(s.id));
  if (offered.length === 0) {
    return (
      <p className="muted small">
        {alreadyIn.length > 0 ? "There is no other task set for this connection. " : "There is no task set for this connection yet. "}
        <Link className="link" href={`/w/${workspaceId}/tasks/sets`}>
          Task sets
        </Link>
      </p>
    );
  }
  const target = offered.find((s) => s.id === chosen) ?? offered[0]!;

  async function add() {
    setBusy(true);
    setProblem("");
    setSaid("");
    try {
      await api.addToTaskSet(workspaceId, target.id, taskIds);
      setSaid(`Added to ${target.name}.`);
      onAdded();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="add-to-set">
      <div className="field-row">
        <label className="field">
          <span className="field-label">Task set</span>
          <select value={target.id} onChange={(event) => setChosen(event.target.value)}>
            {offered.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className="secondary" disabled={busy || taskIds.length === 0} onClick={() => void add()}>
          {taskIds.length > 1 ? `Add ${taskIds.length} tasks` : "Add to set"}
        </button>
      </div>
      {problem ? (
        <p role="alert" className="problem">
          {problem}
        </p>
      ) : null}
      {said ? (
        <p role="status" className="pending">
          {said}{" "}
          <Link className="link" href={`/w/${workspaceId}/tasks/sets/${target.id}`}>
            Open the set
          </Link>
        </p>
      ) : null}
    </div>
  );
}
