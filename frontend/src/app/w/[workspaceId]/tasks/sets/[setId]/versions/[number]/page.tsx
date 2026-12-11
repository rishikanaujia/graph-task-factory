"use client";

// A frozen version of a task set: its tasks in order, as they were frozen.
// Nothing on this page changes anything, and nothing anywhere changes a
// version: the database refuses it.
//
// Beside each task is what has happened to it since: a version is a record of
// what was frozen, and stays one when a task is later rejected or edited.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type Evaluation, type TaskSetVersion } from "@/api/client";
import { EvaluationsTable } from "@/components/evaluations/EvaluationsTable";
import { Notice } from "@/components/Notice";
import { ExportVersion } from "@/components/tasks/ExportVersion";
import { TasksNav } from "@/components/tasks/TasksNav";
import { ShapeCell } from "@/components/tasks/ShapeCell";
import { TaskStanding } from "@/components/tasks/TaskStanding";
import { moment } from "@/lib/audit";
import { evaluationUnderWay } from "@/lib/evaluations";
import { dataStateLabel, save, tasksCount } from "@/lib/tasks";
import { usePolled } from "@/lib/usePolled";

type Loaded = { version: TaskSetVersion; evaluations: Evaluation[] };

export default function VersionPage() {
  const { workspaceId, setId, number } = useParams<{ workspaceId: string; setId: string; number: string }>();
  const { state } = usePolled<Loaded>(
    `${workspaceId}/${setId}/${number}`,
    async () => {
      const [version, evaluations] = await Promise.all([
        api.taskSetVersion(workspaceId, setId, number),
        api.evaluations(workspaceId, { set: setId, version: number }),
      ]);
      return { version, evaluations };
    },
    (loaded) => loaded.evaluations.some(evaluationUnderWay),
  );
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
      <Notice title="The version could not be read">{state.message}</Notice>
    );
  }
  const { version, evaluations } = state.value;
  const since = version.items.filter((i) => i.standing_now !== "approved" || i.current_revision !== i.revision);

  async function download() {
    setBusy(true);
    setProblem("");
    try {
      save(await api.downloadTaskSetVersion(workspaceId, version.set_id, version.number));
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="content wide">
      <h1>Tasks</h1>
      <TasksNav workspaceId={workspaceId} current="sets" />
      <p className="small">
        <Link className="link" href={`/w/${workspaceId}/tasks/sets/${version.set_id}`}>
          {version.set_name_now}
        </Link>
      </p>
      <div className="heading">
        <h2>
          {version.set_name}, version {version.number}
        </h2>
        <div className="actions">
          <Link className="primary" href={`/w/${workspaceId}/tasks/sets/${version.set_id}/versions/${version.number}/evaluate`}>
            Evaluate this version
          </Link>
          <button type="button" className="secondary" disabled={busy} onClick={() => void download()}>
            {busy ? "Preparing" : "Download"}
          </button>
        </div>
      </div>
      <p className="muted">
        {tasksCount(version.tasks)} from {version.connection_name}, frozen {moment(version.frozen_at)} by{" "}
        {version.frozen_by ?? "someone since removed"}. A version never changes.
        {version.set_name !== version.set_name_now ? ` The set is now called ${version.set_name_now}.` : ""}
      </p>
      {version.note ? <p>{version.note}</p> : null}
      {problem ? (
        <p role="alert" className="problem spaced">
          {problem}
        </p>
      ) : null}

      <dl className="facts spaced">
        <div>
          <dt>Fingerprint</dt>
          <dd className="fingerprint">{version.fingerprint}</dd>
        </div>
        <div>
          <dt>What it is</dt>
          <dd>
            A hash over the tasks in order: each task, its revision, and a hash of its question, reference SQL and
            expected result. Two copies with this fingerprint hold the same tasks.
          </dd>
        </div>
        <div>
          <dt>The download</dt>
          <dd>
            The packages in this order, with version.json. It holds reference SQL and rows from the database. Each
            package is checked against this version&apos;s record first; if one is missing or changed, nothing is
            given. The download is recorded.
          </dd>
        </div>
      </dl>

      {since.length > 0 ? (
        <p className="warning" role="note">
          Since this version was frozen, {tasksCount(since.length)} of it {since.length === 1 ? "has" : "have"} been
          rejected in review or edited. The version is as it was: it still holds {since.length === 1 ? "it" : "them"}
          , as frozen.
        </p>
      ) : null}

      <table className="table">
        <caption>The tasks, as frozen</caption>
        <thead>
          <tr>
            <th scope="col">Task</th>
            <th scope="col">Shape</th>
            <th scope="col">Revision</th>
            <th scope="col">Its data, when frozen</th>
            <th scope="col">The task now</th>
          </tr>
        </thead>
        <tbody>
          {version.items.map((item) => (
            <tr key={item.place}>
              <th scope="row">
                <span className="muted">{item.place}. </span>
                <Link className="link" href={`/w/${workspaceId}/tasks/${item.task_id}`}>
                  {item.title}
                </Link>
              </th>
              <td>
                <ShapeCell shape={item.shape} difficulty={item.difficulty} />
              </td>
              <td>{item.revision}</td>
              <td>{dataStateLabel(item.data_state)}</td>
              <td>
                <TaskStanding standing={item.standing_now} />
                {item.current_revision !== item.revision ? (
                  <span className="muted small cell-sub">Edited since: now at revision {item.current_revision}</span>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <ExportVersion workspaceId={workspaceId} setId={version.set_id} number={version.number} tasks={version.tasks} />

      <h2>Evaluations of this version</h2>
      {evaluations.length === 0 ? (
        <p className="pending">This version has not been evaluated.</p>
      ) : (
        <EvaluationsTable workspaceId={workspaceId} evaluations={evaluations} />
      )}

      <p className="muted small spaced">
        A version is a list of tasks that people approved. It was not checked again when it was frozen.
      </p>
    </main>
  );
}
