"use client";

// Two revisions of one task side by side: title, question, the SQL with the
// lines that differ marked, the tables, the result, the checks, and how each
// stands in review. The first is the one in the address; the second may be
// named "current", for the task as it stands.
//
// Everything a model or a person wrote, and every value from the database,
// is shown as text.

import Link from "next/link";
import { useParams } from "next/navigation";
import { api, type TaskCompare, type TaskRevision } from "@/api/client";
import { Notice } from "@/components/Notice";
import { ResultTable } from "@/components/tasks/ResultTable";
import { TaskStanding } from "@/components/tasks/TaskStanding";
import { ago, count } from "@/lib/connections";
import { originLabel, refusedBefore, shapeAndDifficulty } from "@/lib/edits";
import { checkLabel } from "@/lib/runs";
import { usePolled } from "@/lib/usePolled";

function differs(changed: boolean | null | undefined): string {
  if (changed === null || changed === undefined) return "Not known";
  return changed ? "Differs" : "The same";
}

function Side({ revision, task, children }: { revision: TaskRevision; task: string; children: (found: NonNullable<TaskRevision["package"]>) => React.ReactNode }) {
  return (
    <div>
      {revision.package ? (
        children(revision.package)
      ) : (
        <p className="pending">
          Cannot be shown: {revision.package_problem || "the package could not be read."}{" "}
          <Link className="link" href={`${task}/revisions/${revision.number}`}>
            Revision {revision.number}
          </Link>
        </p>
      )}
    </div>
  );
}

export default function CompareRevisionsPage() {
  const { workspaceId, taskId, number, other } = useParams<{ workspaceId: string; taskId: string; number: string; other: string }>();
  const task = `/w/${workspaceId}/tasks/${taskId}`;
  const { state } = usePolled<TaskCompare>(
    `${workspaceId}/${taskId}/${number}/${other}`,
    async () => {
      const second = other === "current" ? String((await api.taskRevisions(workspaceId, taskId)).current) : other;
      return api.compareTaskRevisions(workspaceId, taskId, number, second);
    },
    () => false,
  );

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        The task has no such revisions to compare.{" "}
        <Link className="link" href={task}>
          The task
        </Link>
      </Notice>
    ) : (
      <Notice title="The revisions could not be compared">{state.message}</Notice>
    );
  }
  const found = state.value;
  const sides = [found.a, found.b] as const;
  const named = (revision: TaskRevision) => `Revision ${revision.number}${revision.current ? ", the task as it stands" : ""}`;

  return (
    <main className="content wide">
      <p className="small">
        <Link className="link" href={task}>
          The task
        </Link>
      </p>
      <h1>
        Revision {found.a.number} beside revision {found.b.number}
      </h1>
      {found.a.number === found.b.number ? <p className="pending">This is one revision beside itself.</p> : null}

      <table className="table">
        <caption>What differs</caption>
        <thead>
          <tr>
            <th scope="col">Part</th>
            <th scope="col">Between the two</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">Title</th>
            <td>{differs(found.title_changed)}</td>
          </tr>
          <tr>
            <th scope="row">Question</th>
            <td>{differs(found.question_changed)}</td>
          </tr>
          <tr>
            <th scope="row">Reference SQL</th>
            <td>{differs(found.sql_changed)}</td>
          </tr>
          <tr>
            <th scope="row">Tables read</th>
            <td>{differs(found.tables_changed)}</td>
          </tr>
          <tr>
            <th scope="row">Outline</th>
            <td>
              {found.outline_changed === null || found.outline_changed === undefined
                ? "Not known"
                : found.outline_changed
                  ? "One has the outline the task was drawn from; the other was edited beyond it"
                  : "The same"}
            </td>
          </tr>
          <tr>
            <th scope="row">Expected result</th>
            <td>
              {found.same_result === null || found.same_result === undefined
                ? "Not known: a result's fingerprint was not recorded"
                : found.same_result
                  ? "The same, by the fingerprints recorded"
                  : "Differs"}
            </td>
          </tr>
        </tbody>
      </table>

      <div className="beside">
        {sides.map((revision, n) => (
          <section key={n} aria-label={named(revision)}>
            <h2>
              <Link className="link" href={revision.current ? task : `${task}/revisions/${revision.number}`}>
                {named(revision)}
              </Link>
            </h2>
            <p className="result-head">
              <TaskStanding standing={revision.standing} />
            </p>
            <p className="muted small">
              {originLabel(revision)}, {ago(revision.created_at)}. {shapeAndDifficulty(revision)}. {refusedBefore(revision)}
            </p>
            <h3>Title</h3>
            <p>{revision.title}</p>
            <h3>Question</h3>
            <Side revision={revision} task={task}>
              {(held) => <p className="question">{held.question}</p>}
            </Side>
          </section>
        ))}
      </div>

      <h2>Reference SQL</h2>
      {found.sql_lines.length > 0 ? (
        <>
          <p className="muted small">
            {found.sql_changed
              ? `Lines marked − are only in revision ${found.a.number}; lines marked + are only in revision ${found.b.number}.`
              : "The two revisions have the same SQL."}
          </p>
          <pre className="sql diff" aria-label="The two reference SQLs, line by line">
            {found.sql_lines.map((line, n) => (
              <span key={n} className={`diff-${line.side}`}>
                <span className="diff-mark" aria-label={line.side === "a" ? `only in revision ${found.a.number}` : line.side === "b" ? `only in revision ${found.b.number}` : "in both"}>
                  {line.side === "a" ? "−" : line.side === "b" ? "+" : " "}
                </span>{" "}
                {line.text}
              </span>
            ))}
          </pre>
        </>
      ) : (
        <p className="pending">The two cannot be laid line by line: a package could not be read.</p>
      )}

      <div className="beside">
        {sides.map((revision, n) => (
          <section key={n} aria-label={`${named(revision)}: result and checks`}>
            <h2>Revision {revision.number}</h2>
            <Side revision={revision} task={task}>
              {(held) => (
                <>
                  <h3>Tables read</h3>
                  <p>{held.tables.map((t) => t.name).join(", ") || "None"}</p>
                  <h3>Expected result</h3>
                  <p className="muted small">
                    {count(held.columns.length)} {held.columns.length === 1 ? "column" : "columns"}.
                  </p>
                  <ResultTable found={held} />
                  <h3>Checks</h3>
                  <ul className="checks">
                    {held.checks.map((check) => (
                      <li key={check.name} className={check.passed ? "check-passed" : "check-failed"}>
                        <strong>{checkLabel(check.name)}:</strong> {check.detail}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </Side>
          </section>
        ))}
      </div>
    </main>
  );
}
