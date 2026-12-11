"use client";

// Editing a task: its title, question and reference SQL in fields, starting
// from the task as it stands. An edit is not the task yet. It is put through
// the same checks a generated task goes through, and the page follows it:
// each check as it passes, or the one that refused it. A refused edit changes
// nothing, and the fields stay filled in to try again.
//
// Everything typed here, and everything a model wrote, is shown as text.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useRef, useState } from "react";
import { api, ApiError, type TaskEdit, type TaskEditForm } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { count } from "@/lib/connections";
import { costSays, leftOut } from "@/lib/cost";
import { editLook, editSays, editStatusLabel, editUnderWay } from "@/lib/edits";
import { checkLabel } from "@/lib/runs";
import { usePolled } from "@/lib/usePolled";

type Fields = { title: string; question: string; sql: string };

function Followed({ edit, form, task }: { edit: TaskEdit; form: TaskEditForm; task: string }) {
  const ran = new Map(edit.checks.map((check) => [check.name, check]));
  return (
    <section
      className="result spaced"
      aria-label={edit.kind === "revalidation" ? "This re-validation" : "This edit"}
      aria-live="polite"
    >
      <h2 id="edit-title">{edit.kind === "revalidation" ? "This re-validation" : "This edit"}</h2>
      {edit.kind === "revalidation" ? (
        <p className="muted small">
          The task&apos;s own title, question and SQL, put through the checks again on the data as it is now. Nothing
          a person wrote was changed.
        </p>
      ) : null}
      <p className="result-head">
        <span className={`state state-${editLook(edit.status)}`}>{editStatusLabel(edit)}</span>
        <span className="muted small">of revision {edit.from_revision}</span>
      </p>
      {edit.status === "queued" ? (
        <p className="result-detail">
          It is waiting for the runner, which does one thing at a time: a run or an evaluation may be ahead of it.
        </p>
      ) : null}
      {edit.status === "passed" ? (
        <p className="result-detail">
          Every check passed. The task is now revision {edit.revision}, and waits for review: an approval of an earlier
          revision says nothing of this one.{" "}
          <Link className="link" href={task}>
            Read the task
          </Link>
        </p>
      ) : null}
      {editSays(edit) ? <p className="result-detail">{editSays(edit)}</p> : null}
      {edit.status === "refused" || edit.status === "failed" ? (
        <p className="muted small">The task is as it was. Change the edit below and check it again.</p>
      ) : null}
      {edit.status !== "queued" && !(edit.status === "failed" && edit.checks.length === 0) ? (
        <ul className="checks">
          {form.checks.map((name) => {
            const check = ran.get(name);
            return (
              <li key={name} className={check ? (check.passed ? "check-passed" : "check-failed") : undefined}>
                <strong>
                  {check ? (check.passed ? "Passed" : "Refused") : editUnderWay(edit) ? "Not yet" : "Not run"}:{" "}
                  {checkLabel(name)}
                </strong>{" "}
                {check?.detail ?? ""}
              </li>
            );
          })}
        </ul>
      ) : null}
      {edit.cost && edit.cost.requests > 0 ? (
        <p className="muted small">
          What this check cost: {costSays(edit.cost, edit.cost.currency)}, for {count(edit.cost.requests)}{" "}
          {edit.cost.requests === 1 ? "request" : "requests"} to a model. {leftOut(edit.cost).join(" ")}
        </p>
      ) : null}
      {edit.solver_runs.length > 0 ? (
        <details className="task">
          <summary>What each solver run wrote, given only the question</summary>
          <ul className="checks task-body">
            {edit.solver_runs.map((run, n) => (
              <li key={n}>
                <strong>
                  Run {run.run ?? n + 1}: {run.outcome}
                </strong>
                {run.sql ? <pre className="sql">{run.sql}</pre> : null}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}

export default function EditTaskPage() {
  const { workspaceId, taskId } = useParams<{ workspaceId: string; taskId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const task = `/w/${workspaceId}/tasks/${taskId}`;
  // The edit this page follows: one submitted here, or one that was already under way when the page opened.
  const [followed, setFollowed] = useState<TaskEdit | null>(null);
  const seen = useRef<string | undefined>(undefined);
  const { state, reload } = usePolled<{ form: TaskEditForm; edit: TaskEdit | null }>(
    `${workspaceId}/${taskId}/edit/${followed?.id ?? ""}`,
    async () => {
      let form = await api.taskEditForm(workspaceId, taskId);
      // An edit that was under way when the page opened goes on being followed once it is decided:
      // the form no longer names it then, and its result is what the person is waiting for.
      const id = followed?.id ?? form.under_way?.id ?? seen.current;
      seen.current = id;
      const edit = id ? await api.taskEdit(workspaceId, taskId, id) : null;
      // Decided between the two answers: the form is read again, so that it is not older than the edit.
      if (edit && !editUnderWay(edit) && form.under_way) form = await api.taskEditForm(workspaceId, taskId);
      return { form, edit };
    },
    (found) => found.edit !== null && editUnderWay(found.edit),
  );
  // None until the person types: until then the fields show the task as it stands.
  const [typed, setTyped] = useState<Fields | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        There is no such task.{" "}
        <Link className="link" href={`/w/${workspaceId}/tasks`}>
          All tasks
        </Link>
      </Notice>
    ) : (
      <Notice title="The task could not be read">{state.message}</Notice>
    );
  }
  const { form, edit } = state.value;
  // What the fields start with: what was last asked for here, or else the task as it stands.
  const starting: Fields = edit
    ? { title: edit.title, question: edit.question, sql: edit.sql }
    : { title: form.title ?? "", question: form.question ?? "", sql: form.sql ?? "" };
  const fields = typed ?? starting;
  const underWay = edit !== null && editUnderWay(edit);
  const same =
    form.title !== null &&
    fields.title.trim() === (form.title ?? "").trim() &&
    fields.question.trim() === (form.question ?? "").trim() &&
    fields.sql.trim() === (form.sql ?? "").trim();
  const over =
    fields.title.trim().length > form.max_title
      ? `The title can be at most ${count(form.max_title)} characters.`
      : fields.question.trim().length > form.max_question
        ? `The question can be at most ${count(form.max_question)} characters.`
        : fields.sql.trim().length > form.max_sql
          ? `The SQL can be at most ${count(form.max_sql)} characters.`
          : "";
  const empty = !fields.title.trim() || !fields.question.trim() || !fields.sql.trim();
  const solver = form.models.find((m) => m.role === "solver");

  function change(with_: Partial<Fields>) {
    setTyped({ ...fields, ...with_ });
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      const made = await api.submitTaskEdit(workspaceId, taskId, { revision: form.revision, ...fields });
      setFollowed(made);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      reload();
    } finally {
      setBusy(false);
    }
  }

  async function withdraw(waiting: TaskEdit) {
    setBusy(true);
    setProblem("");
    try {
      await api.withdrawTaskEdit(workspaceId, taskId, waiting.id);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
      reload();
    }
  }

  return (
    <main className="content wide">
      <p className="small">
        <Link className="link" href={task}>
          The task
        </Link>
      </p>
      <h1>Edit this task</h1>
      <p className="lead">
        An edit is not the task yet. It goes through the same {form.checks.length} checks a generated task goes
        through, against the database, and becomes revision {form.revision + 1} only if every one passes. If one
        refuses it, nothing changes and the page says which and why.
      </p>

      {edit ? <Followed edit={edit} form={form} task={task} /> : null}
      {edit && edit.status === "queued" && canChange ? (
        <div className="actions">
          <button type="button" className="secondary destructive" disabled={busy} onClick={() => void withdraw(edit)}>
            Withdraw this edit
          </button>
        </div>
      ) : null}

      {!form.can_submit && !underWay ? (
        <div className="warning" role="note">
          <strong>An edit cannot be checked now.</strong> {form.reason}
        </div>
      ) : null}
      {!canChange ? <p className="muted">An editor or an owner of this workspace can edit a task.</p> : null}

      {form.title === null ? (
        <p className="pending">
          There is nothing to edit: {form.package_problem || "the task's package could not be read."}
        </p>
      ) : (
        <form className="form wide-form" onSubmit={(event) => void submit(event)}>
          <label className="field">
            <span className="field-label">Title</span>
            <input
              type="text"
              value={fields.title}
              disabled={!canChange || underWay}
              onChange={(event) => change({ title: event.target.value })}
            />
          </label>
          <label className="field">
            <span className="field-label">Question</span>
            <textarea
              rows={4}
              value={fields.question}
              disabled={!canChange || underWay}
              onChange={(event) => change({ question: event.target.value })}
            />
          </label>
          <p className="field-hint">
            What a solver is given, and all it is given. It may not name a table or a column, or hold SQL.
          </p>
          <label className="field">
            <span className="field-label">Reference SQL</span>
            <textarea
              rows={10}
              className="code"
              spellCheck={false}
              value={fields.sql}
              disabled={!canChange || underWay}
              onChange={(event) => change({ sql: event.target.value })}
            />
          </label>
          <p className="field-hint">
            One read-only statement. The expected result will be what it returns when it is checked: nobody types a
            result.
          </p>

          <div className="result">
            <p>
              <strong>What will be done.</strong> The checks run in order and stop at the first that refuses:{" "}
              {form.checks.map((name) => checkLabel(name)).join("; ")}. None can be skipped.
            </p>
            <p className="muted small">
              The last asks {solver ? `${solver.model} (${solver.provider}${solver.local ? ", on this installation" : ""})` : "a solver's model"},
              given only the question, to write SQL of its own several times; enough of those must return the same
              result. That is evidence that the question can be answered and read one way, not proof that the SQL is
              right. If it refuses the edit, rewording the question until it passes fits the task to the solver: every
              refused edit is kept and counted on the revision that follows.
            </p>
            <p className="muted small">
              If the SQL no longer reads the tables and filters the task was drawn from, the new revision has no
              outline, and its shape and difficulty are shown as not measured.
            </p>
          </div>
          {over ? (
            <p role="alert" className="problem">
              {over}
            </p>
          ) : null}
          {problem ? (
            <p role="alert" className="problem">
              {problem}
            </p>
          ) : null}
          {canChange ? (
            <div className="actions">
              <button
                type="submit"
                className="primary"
                disabled={busy || underWay || !form.can_submit || same || empty || over !== ""}
              >
                {busy ? "Sending" : "Check this edit"}
              </button>
              <Link className="secondary" href={task}>
                Back to the task
              </Link>
            </div>
          ) : null}
          {canChange && !same && empty && form.can_submit && !underWay ? (
            <p className="why-not">A title, a question and the SQL are each needed before the edit can be checked.</p>
          ) : null}
          {canChange && same && form.can_submit && !underWay ? (
            <p className="muted small">Nothing is changed yet: this is the task as it stands.</p>
          ) : null}
        </form>
      )}
    </main>
  );
}
