"use client";

// One task set: its tasks in the order they were added, what stops it being
// frozen, what a person freezing it should know, and its versions.
//
// A set is a working list. Freezing makes a version that never changes; the
// set goes on being worked on, and each freeze makes the next version.

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type TaskSet, type TaskSetCheck } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { DataChecks } from "@/components/tasks/DataChecks";
import { DataStanding } from "@/components/tasks/DataStanding";
import { TasksNav } from "@/components/tasks/TasksNav";
import { ShapeCell } from "@/components/tasks/ShapeCell";
import { TaskStanding } from "@/components/tasks/TaskStanding";
import { ago, count } from "@/lib/connections";
import { dataStateLabel, shortFingerprint, tasksCount } from "@/lib/tasks";
import { usePolled } from "@/lib/usePolled";

// What is read for the page. The check asks the reader about every package; when it cannot be made the
// set is still shown, and the page says the check was not made.
type Loaded = { set: TaskSet; check: TaskSetCheck | null; unchecked: string };

export default function TaskSetPage() {
  const { workspaceId, setId } = useParams<{ workspaceId: string; setId: string }>();
  const { session } = useSession();
  const router = useRouter();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const { state, reload } = usePolled<Loaded>(
    `${workspaceId}/${setId}`,
    async () => {
      const set = await api.taskSet(workspaceId, setId);
      if (set.items.length === 0) return { set, check: null, unchecked: "" };
      try {
        return { set, check: await api.checkTaskSet(workspaceId, setId), unchecked: "" };
      } catch (error) {
        return { set, check: null, unchecked: error instanceof Error ? error.message : "The check could not be made." };
      }
    },
    () => false,
  );
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [note, setNote] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState("");
  const [about, setAbout] = useState("");

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        There is no such task set.{" "}
        <Link className="link" href={`/w/${workspaceId}/tasks/sets`}>
          All task sets
        </Link>
      </Notice>
    ) : (
      <Notice title="The task set could not be read">{state.message}</Notice>
    );
  }
  const { set, check, unchecked } = state.value;
  const base = `/w/${workspaceId}/tasks/sets/${set.id}`;
  const checked = new Map((check?.tasks ?? []).map((c) => [c.task_id, c]));
  const unreadable = (check?.tasks ?? []).filter((c) => !c.readable);
  const changed = (check?.tasks ?? []).filter((c) => c.readable && c.data_state === "changed");
  const stopped = set.blockers.length > 0 || unreadable.length > 0;

  async function act(what: () => Promise<unknown>, then?: () => void) {
    setBusy(true);
    setProblem("");
    try {
      await what();
      then?.();
      reload();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      reload();
    } finally {
      setBusy(false);
    }
  }

  async function freeze(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      const version = await api.freezeTaskSet(workspaceId, set.id, note);
      router.push(`${base}/versions/${version.number}`);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      setBusy(false);
      reload();
    }
  }

  return (
    <main className="content wide">
      <h1>Tasks</h1>
      <TasksNav workspaceId={workspaceId} current="sets" />
      {renaming ? (
        <form
          className="form"
          onSubmit={(event) => {
            event.preventDefault();
            void act(
              () => api.changeTaskSet(workspaceId, set.id, name, about),
              () => setRenaming(false),
            );
          }}
        >
          <label className="field">
            <span className="field-label">Name</span>
            <input required autoFocus value={name} onChange={(event) => setName(event.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">What it is for (optional)</span>
            <textarea rows={2} value={about} onChange={(event) => setAbout(event.target.value)} />
          </label>
          <div className="actions">
            <button type="submit" className="primary" disabled={busy || !name.trim()}>
              Save
            </button>
            <button type="button" className="secondary" onClick={() => setRenaming(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <>
          <div className="heading">
            <h2>{set.name}</h2>
            {canChange ? (
              <button
                type="button"
                className="secondary"
                onClick={() => {
                  setName(set.name);
                  setAbout(set.note);
                  setRenaming(true);
                }}
              >
                Rename
              </button>
            ) : null}
          </div>
          <p className="muted">
            A working list of {tasksCount(set.tasks)} from{" "}
            <Link className="link" href={`/w/${workspaceId}/connections/${set.connection_id}`}>
              {set.connection_name}
            </Link>
            . {set.note}
          </p>
        </>
      )}

      {problem ? (
        <p role="alert" className="problem spaced">
          {problem}
        </p>
      ) : null}

      {set.items.length === 0 ? (
        <p className="pending">
          The set is empty. Add approved tasks from{" "}
          <Link className="link" href={`/w/${workspaceId}/tasks`}>
            All tasks
          </Link>
          : choose this connection and &quot;Approved&quot;, tick the tasks, and add them here; or add one from its own
          page.
        </p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Task</th>
              <th scope="col">Shape</th>
              <th scope="col">Review</th>
              <th scope="col">Its data</th>
              <th scope="col">
                <span className="visually-hidden">Take out</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {set.items.map((task, n) => {
              const known = checked.get(task.id);
              return (
                <tr key={task.id}>
                  <th scope="row">
                    <span className="muted">{n + 1}. </span>
                    <Link className="link" href={`/w/${workspaceId}/tasks/${task.id}`}>
                      {task.title}
                    </Link>
                  </th>
                  <td>
                    <ShapeCell shape={task.shape} difficulty={task.difficulty} />
                  </td>
                  <td>
                    <TaskStanding standing={task.standing} />
                  </td>
                  <td>
                    <DataStanding standing={task.data} />
                    {task.data_checked_at ? (
                      <span className="muted small cell-sub">checked {ago(task.data_checked_at)}</span>
                    ) : null}
                    {/* And what the graph knows of its tables, which needs no check: only as fresh as the last build. */}
                    {!known ? null : !known.readable ? (
                      <span className="state state-failed">Package cannot be read</span>
                    ) : (
                      <span className="muted small cell-sub">Its tables, by the graph: {dataStateLabel(known.data_state).toLowerCase()}</span>
                    )}
                    {known && (known.problem || known.detail) ? (
                      <span className="muted small cell-sub">{known.problem || known.detail}</span>
                    ) : null}
                  </td>
                  <td>
                    {canChange ? (
                      <button
                        type="button"
                        className="secondary"
                        disabled={busy}
                        aria-label={`Take out ${task.title}`}
                        onClick={() => void act(() => api.removeFromTaskSet(workspaceId, set.id, task.id))}
                      >
                        Take out
                      </button>
                    ) : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {check ? (
        <p className="muted small spaced">
          {check.graph_built_at
            ? `Each task's tables were compared with the graph as built ${ago(check.graph_built_at)}. A graph is as fresh as its last build.`
            : "There is no graph to compare the tasks' tables with, so whether their data has changed is not known."}
        </p>
      ) : null}

      {set.notes.length > 0 ? (
        <div className="warning spaced" role="note">
          <strong>Before you freeze.</strong>
          <ul>
            {set.notes.map((note) => (
              <li key={note.code}>{note.message}</li>
            ))}
          </ul>
          Freezing is not refused for it: a check is only ever true as of when it ran.
        </div>
      ) : null}
      {set.items.length > 0 ? (
        <DataChecks
          workspaceId={workspaceId}
          connectionId={set.connection_id}
          canChange={canChange}
          label={set.notes.length > 0 ? "Check them now" : "Check again"}
          onDone={reload}
        />
      ) : null}

      <section className="result spaced" aria-labelledby="freeze-title">
        <h2 id="freeze-title">Freeze</h2>
        <p>
          Freezing makes version {(set.latest_version ?? 0) + 1} of this set: these tasks, in this order, as they
          are now. A version never changes. The set can go on being changed, and frozen again.
        </p>
        {stopped ? (
          <div className="warning" role="note">
            <strong>It cannot be frozen as it stands.</strong>
            <ul>
              {set.blockers.map((blocker) => (
                <li key={blocker.code}>{blocker.message}</li>
              ))}
              {unreadable.length > 0 ? (
                <li>
                  {unreadable.length === 1
                    ? "1 task's package cannot be read. Take it out."
                    : `The packages of ${count(unreadable.length)} tasks cannot be read. Take them out.`}
                </li>
              ) : null}
            </ul>
          </div>
        ) : null}
        {!stopped && changed.length > 0 ? (
          <div className="warning" role="note">
            <strong>Before you freeze.</strong> The data of {tasksCount(changed.length)} may have changed since{" "}
            {changed.length === 1 ? "it was" : "they were"} validated, so {changed.length === 1 ? "its" : "their"}{" "}
            expected result may no longer be what the SQL returns. Freezing is not refused for it; the version
            records it.
          </div>
        ) : null}
        {unchecked ? (
          <p className="warning" role="note">
            The tasks&apos; packages could not be looked at just now: {unchecked} Freezing will look again, and is
            refused if it cannot.
          </p>
        ) : null}
        {canChange ? (
          <form className="form" onSubmit={(event) => void freeze(event)}>
            <label className="field">
              <span className="field-label">A note on this version (optional)</span>
              <input value={note} onChange={(event) => setNote(event.target.value)} disabled={stopped} />
            </label>
            <div className="actions">
              <button type="submit" className="primary" disabled={busy || stopped}>
                Freeze as version {(set.latest_version ?? 0) + 1}
              </button>
            </div>
          </form>
        ) : (
          <p className="muted small">An editor or an owner of this workspace can freeze it.</p>
        )}
      </section>

      <h2>Versions</h2>
      {set.versions.length === 0 ? (
        <p className="pending">This set has never been frozen.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Version</th>
              <th scope="col">Frozen</th>
              <th scope="col">Tasks</th>
              <th scope="col">Fingerprint</th>
            </tr>
          </thead>
          <tbody>
            {set.versions.map((version) => (
              <tr key={version.number}>
                <th scope="row">
                  <Link className="link" href={`${base}/versions/${version.number}`}>
                    Version {version.number}
                  </Link>
                  {version.note ? <span className="muted small cell-sub">{version.note}</span> : null}
                </th>
                <td>
                  {ago(version.frozen_at)}
                  <span className="muted small cell-sub">by {version.frozen_by ?? "someone since removed"}</span>
                </td>
                <td>{tasksCount(version.tasks)}</td>
                <td className="fingerprint">{shortFingerprint(version.fingerprint)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {canChange && set.versions.length === 0 ? (
        <section className="danger-zone" aria-labelledby="delete-title">
          <h2 id="delete-title">Delete this set</h2>
          <p>The list is deleted; its tasks are untouched. A set that has been frozen is kept, with its versions.</p>
          <button
            type="button"
            className="secondary destructive"
            disabled={busy}
            onClick={() =>
              void act(
                () => api.deleteTaskSet(workspaceId, set.id),
                () => router.push(`/w/${workspaceId}/tasks/sets`),
              )
            }
          >
            Delete set
          </button>
        </section>
      ) : null}
    </main>
  );
}
