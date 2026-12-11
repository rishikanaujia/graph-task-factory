"use client";

// What a run starts with in this workspace: how many tasks, which shapes, the
// most joins, the repairs allowed. The start form begins with these, and an
// editor still changes any of them for a run.
//
// Nothing here reaches the checks or the limits on queries: no setting does.

import { useParams } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type RunDefaults } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { SettingsNav } from "@/components/settings/SettingsNav";
import { count } from "@/lib/connections";
import { SHAPES, type ShapeName } from "@/lib/runs";
import { usePolled } from "@/lib/usePolled";

function Form({ loaded, isOwner, workspaceId }: { loaded: RunDefaults; isOwner: boolean; workspaceId: string }) {
  const [saved, setSaved] = useState(loaded);
  const [tasks, setTasks] = useState(String(loaded.count));
  const [shapes, setShapes] = useState<ShapeName[]>(loaded.shapes);
  const [maxJoins, setMaxJoins] = useState(String(loaded.max_joins));
  const [repairs, setRepairs] = useState(String(loaded.repairs));
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [done, setDone] = useState(false);

  const wanted = Number(tasks);
  const invalid =
    !Number.isInteger(wanted) || wanted < 1 || wanted > saved.max_tasks
      ? `Choose between 1 and ${count(saved.max_tasks)} tasks.`
      : shapes.length === 0
        ? "Choose at least one shape."
        : "";

  async function save(event: React.FormEvent) {
    event.preventDefault();
    setDone(false);
    if (invalid) {
      setProblem(invalid);
      return;
    }
    setBusy(true);
    setProblem("");
    try {
      const now = await api.setRunDefaults(workspaceId, {
        count: wanted,
        shapes,
        max_joins: Number(maxJoins),
        repairs: Number(repairs),
      });
      setSaved(now);
      setShapes(now.shapes);
      setDone(true);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="form" onSubmit={(event) => void save(event)} noValidate>
      <p className="muted small">
        {saved.set_by_workspace
          ? "These were set for this workspace."
          : "This workspace has set none: these are the installation's."}
      </p>
      <label className="field field-short">
        <span className="field-label">Tasks to propose</span>
        <input inputMode="numeric" value={tasks} disabled={!isOwner} onChange={(event) => setTasks(event.target.value)} />
      </label>
      <p className="field-hint">At most {count(saved.max_tasks)} in one run on this installation.</p>
      <fieldset className="field">
        <legend className="field-label">Shapes</legend>
        {SHAPES.map((shape) => (
          <label className="check" key={shape.value}>
            <input
              type="checkbox"
              disabled={!isOwner}
              checked={shapes.includes(shape.value)}
              onChange={(event) =>
                setShapes((was) => (event.target.checked ? [...was, shape.value] : was.filter((s) => s !== shape.value)))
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
          <select value={maxJoins} disabled={!isOwner} onChange={(event) => setMaxJoins(event.target.value)}>
            {["0", "1", "2", "3"].map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
        <label className="field field-short">
          <span className="field-label">Repairs allowed</span>
          <select value={repairs} disabled={!isOwner} onChange={(event) => setRepairs(event.target.value)}>
            {["0", "1", "2", "3"].map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
      </div>
      {problem ? (
        <p role="alert" className="problem">
          {problem}
        </p>
      ) : null}
      {done ? (
        <p role="status" className="pending">
          Saved. The start form begins with these from now on.
        </p>
      ) : null}
      {isOwner ? (
        <div className="actions">
          <button type="submit" className="primary" disabled={busy}>
            Save defaults
          </button>
        </div>
      ) : (
        <p className="muted small">Only an owner of this workspace changes these.</p>
      )}
    </form>
  );
}

export default function RunDefaultsPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const { state } = usePolled(workspaceId, () => api.runDefaults(workspaceId), () => false);

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return <Notice title={state.notFound ? "Not found" : "The defaults could not be read"}>{state.message}</Notice>;
  }
  return (
    <main className="content">
      <h1>Settings</h1>
      <SettingsNav workspaceId={workspaceId} current="run-defaults" isOwner={role === "owner"} />
      <h2>Run defaults</h2>
      <p className="lead">
        What the form for starting a run begins with. An editor can still change any of it for one run. Nothing
        here changes the checks a task must pass.
      </p>
      <Form loaded={state.value} isOwner={role === "owner"} workspaceId={workspaceId} />
    </main>
  );
}
