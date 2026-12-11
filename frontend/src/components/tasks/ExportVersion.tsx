"use client";

// Exporting a frozen version as benchmark-style records: the format, what to
// leave out, and the one name the database goes by in the file. Before the
// button, the page says exactly what the file will hold. Nothing is exported
// until the button is pressed, and each export is recorded.

import { useId, useState } from "react";
import { api, ApiError } from "@/api/client";
import { dbIdProblem, EXPORT_FORMATS, exportCaution, exportHolds, type ExportChoices } from "@/lib/exports";
import { save } from "@/lib/tasks";

export function ExportVersion({ workspaceId, setId, number, tasks }: { workspaceId: string; setId: string; number: number; tasks: number }) {
  const [choices, setChoices] = useState<ExportChoices>({ format: "records", sql: true, results: true, dbId: "" });
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const hint = useId();
  const named = dbIdProblem(choices.dbId);

  async function exportIt(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      save(await api.exportTaskSetVersion(workspaceId, setId, number, choices));
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="result spaced" aria-labelledby="export-title">
      <h2 id="export-title">Export as records</h2>
      <p className="muted small">
        One line of JSON for each task, for tools that read such records. These are the field names benchmarks use,
        not those benchmarks: no database is shipped, and the SQL is for the database it was validated on, so a
        benchmark&apos;s own scoring scripts cannot score the file as it is.
      </p>
      <form className="form" onSubmit={(event) => void exportIt(event)}>
        <fieldset className="field">
          <legend className="field-label">Format</legend>
          {EXPORT_FORMATS.map((format) => (
            <label className="check" key={format.value}>
              <input
                type="radio"
                name="export-format"
                checked={choices.format === format.value}
                onChange={() => setChoices({ ...choices, format: format.value })}
              />
              <span>
                <strong>{format.label}</strong> <span className="muted small">{format.about}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <label className="check">
          <input type="checkbox" checked={!choices.sql} onChange={(event) => setChoices({ ...choices, sql: !event.target.checked })} />
          <span>Leave out the reference SQL</span>
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={!choices.results}
            onChange={(event) => setChoices({ ...choices, results: !event.target.checked })}
          />
          <span>Leave out the expected results</span>
        </label>
        <label className="field">
          <span className="field-label">Name for the database in the file</span>
          <input
            type="text"
            value={choices.dbId}
            placeholder="The database's own name"
            aria-describedby={hint}
            onChange={(event) => setChoices({ ...choices, dbId: event.target.value })}
          />
        </label>
        <p id={hint} className="field-hint">
          The one name in the file. Type another so that the database&apos;s own name does not leave with it. The file
          names no person and no connection.
        </p>
        <p>
          <strong>What the file will hold.</strong> {exportHolds(tasks, choices)} {exportCaution(choices)}
        </p>
        {named ? (
          <p role="alert" className="problem">
            {named}
          </p>
        ) : null}
        {problem ? (
          <p role="alert" className="problem">
            {problem}
          </p>
        ) : null}
        <div className="actions">
          <button type="submit" className="secondary" disabled={busy || named !== ""}>
            {busy ? "Preparing" : "Export"}
          </button>
        </div>
      </form>
    </section>
  );
}
