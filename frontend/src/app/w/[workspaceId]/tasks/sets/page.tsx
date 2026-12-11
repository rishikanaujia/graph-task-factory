"use client";

// Task sets: named working lists of approved tasks, each of one connection.
// A set is not what anything is measured on; a frozen version of one is.

import { Empty } from "@/components/Empty";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type Connection, type TaskSetSummary } from "@/api/client";
import { useSession } from "@/components/session";
import { TasksNav } from "@/components/tasks/TasksNav";
import { ago } from "@/lib/connections";
import { tasksCount } from "@/lib/tasks";
import { usePolled } from "@/lib/usePolled";

type Loaded = { sets: TaskSetSummary[]; connections: Connection[] };

export default function TaskSets() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const router = useRouter();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const { state } = usePolled<Loaded>(
    workspaceId,
    async () => {
      const [sets, connections] = await Promise.all([api.taskSets(workspaceId), api.connections(workspaceId)]);
      return { sets, connections };
    },
    () => false,
  );
  const [connection, setConnection] = useState("");
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  const loaded = state.status === "ready" ? state.value : null;
  const chosen = connection || loaded?.connections[0]?.id || "";

  async function create(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      const made = await api.createTaskSet(workspaceId, chosen, name, note);
      router.push(`/w/${workspaceId}/tasks/sets/${made.id}`);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      setBusy(false);
    }
  }

  return (
    <main className="content wide">
      <h1>Tasks</h1>
      <TasksNav workspaceId={workspaceId} current="sets" />
      <h2>Task sets</h2>
      <p className="lead">
        A task set is a working list of approved tasks from one connection. Freezing a set makes a version: a list
        that never changes, so that two measurements a month apart are of the same tasks.
      </p>
      {state.status === "loading" ? <p className="pending">Loading</p> : null}
      {state.status === "failed" ? (
        <p role="alert" className="problem spaced">
          {state.message}
        </p>
      ) : null}
      {loaded && loaded.sets.length === 0 ? (
        <Empty>There is no task set yet. A set gathers approved tasks of one connection; make one below.</Empty>
      ) : null}
      {loaded && loaded.sets.length > 0 ? (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Set</th>
              <th scope="col">Connection</th>
              <th scope="col">Tasks</th>
              <th scope="col">Latest version</th>
            </tr>
          </thead>
          <tbody>
            {loaded.sets.map((set) => (
              <tr key={set.id}>
                <th scope="row">
                  <Link className="link" href={`/w/${workspaceId}/tasks/sets/${set.id}`}>
                    {set.name}
                  </Link>
                  <span className="muted small cell-sub">
                    {set.note ? `${set.note} ` : ""}Changed {ago(set.changed_at)}
                  </span>
                </th>
                <td>{set.connection_name}</td>
                <td>{tasksCount(set.tasks)}</td>
                <td>
                  {set.latest_version === null || set.latest_version === undefined ? (
                    <span className="muted">Never frozen</span>
                  ) : (
                    <Link className="link" href={`/w/${workspaceId}/tasks/sets/${set.id}/versions/${set.latest_version}`}>
                      Version {set.latest_version}
                    </Link>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}

      {loaded && canChange ? (
        <>
          <h2>New set</h2>
          {loaded.connections.length === 0 ? (
            <p className="pending">There is no connection yet, so there are no tasks to gather.</p>
          ) : (
            <form className="form" onSubmit={(event) => void create(event)}>
              <label className="field">
                <span className="field-label">Connection</span>
                <select value={chosen} onChange={(event) => setConnection(event.target.value)}>
                  {loaded.connections.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </label>
              <p className="field-hint">Every task of a set comes from one connection: a version is answered on one database.</p>
              <label className="field">
                <span className="field-label">Name</span>
                <input required value={name} onChange={(event) => setName(event.target.value)} />
              </label>
              <label className="field">
                <span className="field-label">What it is for (optional)</span>
                <textarea rows={2} value={note} onChange={(event) => setNote(event.target.value)} />
              </label>
              {problem ? (
                <p role="alert" className="problem">
                  {problem}
                </p>
              ) : null}
              <div className="actions">
                <button type="submit" className="primary" disabled={busy || !name.trim()}>
                  Make set
                </button>
                {name.trim() ? null : <span className="why-not">Give the set a name.</span>}
              </div>
            </form>
          )}
        </>
      ) : null}
    </main>
  );
}
