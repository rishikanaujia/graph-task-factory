"use client";

// The Tasks section of the frame: every accepted task of the workspace, those
// waiting for review first, narrowed by how they stand and by connection.
//
// Only accepted tasks are here. A task the checks rejected is on its run's
// page and never became a task.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type Connection, type TaskList } from "@/api/client";
import { useSession } from "@/components/session";
import { AddToSet } from "@/components/tasks/AddToSet";
import { DataChecks } from "@/components/tasks/DataChecks";
import { DataStanding } from "@/components/tasks/DataStanding";
import { TasksNav } from "@/components/tasks/TasksNav";
import { ShapeCell } from "@/components/tasks/ShapeCell";
import { TaskStanding } from "@/components/tasks/TaskStanding";
import { ago, count } from "@/lib/connections";
import { DATA_STANDINGS } from "@/lib/dataChecks";
import { reviewedBy, save, shareApproved, STANDINGS } from "@/lib/tasks";
import { usePolled } from "@/lib/usePolled";

// Tasks on one page of the list.
const PAGE = 50;

type Loaded = { list: TaskList; connections: Connection[] };

export default function Tasks() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  // The tasks ticked to be added to a set. Only approved tasks of one connection can be ticked.
  const [picked, setPicked] = useState<string[]>([]);
  const [standing, setStanding] = useState("waiting");
  const [connection, setConnection] = useState("");
  // How the tasks' data stands: any, or one of still answers, stale and not checked.
  const [data, setData] = useState("");
  const [offset, setOffset] = useState(0);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const { state, reload } = usePolled<Loaded>(
    `${workspaceId}/${standing}/${connection}/${data}/${offset}`,
    async () => {
      const [list, connections] = await Promise.all([
        api.tasks(workspaceId, { standing, connection, data, limit: PAGE, offset }),
        api.connections(workspaceId),
      ]);
      return { list, connections };
    },
    () => false,
  );

  function choose(next: string) {
    setStanding(next);
    setOffset(0);
    setPicked([]);
  }

  const loaded = state.status === "ready" ? state.value : null;
  // The one connection in view: the one chosen, or the workspace's only one, for which no choice is offered.
  const one = connection || (loaded?.connections.length === 1 ? loaded.connections[0]!.id : "");

  async function downloadApproved() {
    setBusy(true);
    setProblem("");
    try {
      save(await api.downloadApproved(workspaceId, one));
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  const counts = loaded?.list.counts;
  const share = counts ? shareApproved(counts) : "";
  // Gathering into a set: an editor, looking at one connection's approved tasks.
  const gathering = canChange && one !== "" && standing === "approved";

  return (
    <main className="content wide">
      <h1>Tasks</h1>
      <TasksNav workspaceId={workspaceId} current="" />
      <p className="lead">
        Tasks the checks accepted. Each waits for a person to read it and approve it, or reject it with a reason.
        Review does not change whether a task is valid; it records whether someone who knows the database would use
        it.
      </p>

      <div className="toolbar">
        {/* A filter is a choice among four, not an action: one control, the chosen part raised. */}
        <div className="segmented" role="group" aria-label="Which tasks to show">
          {[...STANDINGS, { value: "", label: "All" }].map((s) => (
            <button
              key={s.value || "all"}
              type="button"
              className="segment"
              aria-pressed={standing === s.value}
              onClick={() => choose(s.value)}
            >
              {s.label}
              {counts && s.value ? ` (${count(counts[s.value as "waiting" | "approved" | "rejected"])})` : ""}
            </button>
          ))}
        </div>
        {loaded && loaded.connections.length > 1 ? (
          <label className="field toolbar-filter">
            <span className="field-label">Connection</span>
            <select
              value={connection}
              onChange={(event) => {
                setConnection(event.target.value);
                setOffset(0);
                setPicked([]);
              }}
            >
              <option value="">Every connection</option>
              {loaded.connections.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <label className="field toolbar-filter">
          <span className="field-label">Its data</span>
          <select
            value={data}
            onChange={(event) => {
              setData(event.target.value);
              setOffset(0);
              setPicked([]);
            }}
          >
            <option value="">However it stands</option>
            {DATA_STANDINGS.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
                {loaded ? ` (${count(loaded.list.data_counts[s.value])})` : ""}
              </option>
            ))}
          </select>
        </label>
      </div>
      {share ? <p className="muted small spaced">{share}.</p> : null}
      {loaded && loaded.list.data_counts.stale > 0 && data !== "stale" ? (
        <p className="warning spaced" role="note">
          {loaded.list.data_counts.stale === 1 ? "1 task is" : `${count(loaded.list.data_counts.stale)} tasks are`}{" "}
          stale: the reference SQL no longer returns the result it was validated with.{" "}
          <button type="button" className="link" onClick={() => { setData("stale"); setStanding(""); setOffset(0); setPicked([]); }}>
            Show {loaded.list.data_counts.stale === 1 ? "it" : "them"}
          </button>
        </p>
      ) : null}

      {state.status === "loading" ? <p className="pending">Loading</p> : null}
      {state.status === "failed" ? (
        <p role="alert" className="problem spaced">
          {state.message}
        </p>
      ) : null}
      {problem ? (
        <p role="alert" className="problem spaced">
          {problem}
        </p>
      ) : null}

      {loaded && loaded.list.tasks.length === 0 ? (
        <p className="pending">
          {data !== ""
            ? "No task here has data that stands that way."
            : standing === "waiting"
            ? "No task is waiting for review."
            : standing === ""
              ? "No task has been accepted yet. Tasks are made by runs."
              : `No task is ${standing === "approved" ? "approved" : "rejected in review"}.`}{" "}
          <Link className="link" href={`/w/${workspaceId}/runs`}>
            Runs
          </Link>
        </p>
      ) : null}

      {loaded && loaded.list.tasks.length > 0 ? (
        <>
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Task</th>
                <th scope="col">Connection</th>
                <th scope="col">Shape</th>
                <th scope="col">Review</th>
                <th scope="col">Its data</th>
              </tr>
            </thead>
            <tbody>
              {loaded.list.tasks.map((task) => (
                <tr key={task.id}>
                  <th scope="row">
                    {gathering ? (
                      <input
                        type="checkbox"
                        className="tick"
                        aria-label={`Choose ${task.title}`}
                        checked={picked.includes(task.id)}
                        onChange={(event) =>
                          setPicked((was) => (event.target.checked ? [...was, task.id] : was.filter((t) => t !== task.id)))
                        }
                      />
                    ) : null}
                    <Link className="link" href={`/w/${workspaceId}/tasks/${task.id}`}>
                      {task.title}
                    </Link>
                    <span className="muted small cell-sub">
                      {task.tables.join(", ")}; accepted {ago(task.created_at)}
                    </span>
                  </th>
                  <td>{task.connection_name}</td>
                  <td>
                    <ShapeCell shape={task.shape} difficulty={task.difficulty} />
                  </td>
                  <td>
                    <TaskStanding standing={task.standing} />
                    {task.reviewed_at ? (
                      <span className="muted small cell-sub">
                        {reviewedBy(task)}, {ago(task.reviewed_at)}
                      </span>
                    ) : null}
                  </td>
                  <td>
                    <DataStanding standing={task.data} />
                    {task.data_checked_at ? (
                      <span className="muted small cell-sub">checked {ago(task.data_checked_at)}</span>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="actions spaced">
            {offset > 0 ? (
              <button type="button" className="secondary" onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                Earlier
              </button>
            ) : null}
            {offset + loaded.list.tasks.length < loaded.list.total ? (
              <button type="button" className="secondary" onClick={() => setOffset(offset + PAGE)}>
                More
              </button>
            ) : null}
            <span className="muted small">
              {count(offset + 1)} to {count(offset + loaded.list.tasks.length)} of {count(loaded.list.total)}
            </span>
          </div>
        </>
      ) : null}

      {loaded && one ? (
        <DataChecks workspaceId={workspaceId} connectionId={one} canChange={canChange} onDone={reload} />
      ) : null}

      {loaded && gathering && loaded.list.tasks.length > 0 ? (
        <div className="result spaced">
          <p>
            <strong>Gather into a task set.</strong> Tick approved tasks above and add them to a set of this
            connection. {picked.length === 0 ? "None is ticked." : `${count(picked.length)} ticked.`}
          </p>
          <AddToSet
            workspaceId={workspaceId}
            connectionId={one}
            taskIds={picked}
            onAdded={() => setPicked([])}
          />
        </div>
      ) : null}

      {loaded && one && standing === "approved" && loaded.list.total > 0 ? (
        <div className="result spaced">
          <p>
            Download this connection&apos;s {count(loaded.list.total)} approved{" "}
            {loaded.list.total === 1 ? "task" : "tasks"} as packages in one archive. It holds their reference SQL and
            the rows their SQL returned, which are values from the database. The download is recorded.
          </p>
          <div className="actions">
            <button type="button" className="secondary" disabled={busy} onClick={() => void downloadApproved()}>
              {busy ? "Preparing" : "Download approved tasks"}
            </button>
          </div>
        </div>
      ) : null}
    </main>
  );
}
