// What the run screens say: how a run stands, how a task ended, and what a run
// sends to which model. The API's own sentences are shown beside these; they
// are the short labels.
//
// A task that was not accepted is never called just "rejected": it is rejected
// by the checks, ambiguous, unsolved or not written, and each means something
// different.

import type { Run, RunRole, RunTask } from "@/api/client";
import { count } from "@/lib/connections";

export const SHAPES = [
  { value: "filter", label: "Filter", about: "rows of one table that match a stored value" },
  { value: "join", label: "Join", about: "rows found by following joins from one table to others" },
  { value: "aggregate", label: "Aggregate", about: "a count or a total for each group" },
  { value: "ranking", label: "Ranking", about: "the top few groups by a count or a total" },
] as const;

export type ShapeName = (typeof SHAPES)[number]["value"];

export function shapeLabel(shape: string): string {
  return SHAPES.find((s) => s.value === shape)?.label ?? shape;
}

const RUN_LABELS: Record<string, string> = {
  queued: "Waiting for the runner",
  running: "Running",
  interrupted: "Interrupted",
  finished: "Finished",
  failed: "Failed",
  cancelled: "Cancelled",
  // Ended at the workspace's monthly limit, keeping what was decided.
  stopped: "Stopped at the limit",
};

export function runLabel(run: Pick<Run, "status">): string {
  return RUN_LABELS[run.status] ?? run.status;
}

/** The look of a run's state: the same four looks every state on these screens has. */
export function runLook(run: Pick<Run, "status">): "ok" | "failed" | "testing" | "none" {
  if (run.status === "finished") return "ok";
  if (run.status === "failed" || run.status === "interrupted") return "failed";
  return run.status === "cancelled" || run.status === "stopped" ? "none" : "testing";
}

/** Whether a run may still change by itself: waiting, at work, or interrupted and able to be carried on. */
export function runUnderWay(run: Pick<Run, "status"> | null | undefined): boolean {
  return !!run && (run.status === "queued" || run.status === "running" || run.status === "interrupted");
}

const TASK_LABELS: Record<string, string> = {
  pending: "Not decided yet",
  accepted: "Accepted",
  ambiguous: "Ambiguous",
  unsolved: "Unsolved",
  "rejected by the checks": "Rejected by the checks",
  "not written": "Not written",
};

export function taskLabel(task: Pick<RunTask, "status">): string {
  return TASK_LABELS[task.status] ?? task.status;
}

export function taskLook(task: Pick<RunTask, "status">): "ok" | "failed" | "testing" | "none" {
  if (task.status === "accepted") return "ok";
  return task.status === "pending" ? "none" : "failed";
}

/** What each way of not being accepted means, in a sentence. */
export const TASK_MEANS: Record<string, string> = {
  ambiguous:
    "The SQL passed every other check, but solver runs given only the question agreed on a different result: the question can be read another way.",
  unsolved:
    "The SQL passed every other check, but too few solver runs given only the question reached its result.",
  "rejected by the checks": "A check refused the SQL, and the repairs allowed did not mend it.",
  "not written": "The author gave no usable answer, so there was nothing to check.",
};

/** A check's name as the engine has it, made readable: sql_follows_the_outline -> "SQL follows the outline". */
export function checkLabel(name: string): string {
  const words = name.replaceAll("_", " ");
  return words.startsWith("sql ") ? `SQL ${words.slice(4)}` : words[0]!.toUpperCase() + words.slice(1);
}

/** How many tasks a run has decided, of how many: its proposals once they are in, what was asked for before. */
export function decided(run: Run): { done: number; total: number } {
  const c = run.counts;
  const done = c.accepted + c.ambiguous + c.unsolved + c.rejected_by_the_checks + c.not_written;
  return { done, total: run.found ? done + c.pending : run.asked.count };
}

/** Where a run is, in a sentence. */
export function whereItIs(run: Run): string {
  if (run.status === "queued") return "Waiting for the runner to take it.";
  if (run.status === "interrupted") {
    return "The service carrying it out stopped. What it stored is kept: it carries on when a runner starts, or when an editor asks.";
  }
  if (run.status !== "running") return "";
  if (run.cancel_requested) return "Stopping before its next attempt at a task.";
  if (run.stage === "proposing") return "Proposing: drawing outlines from the graph and asking the designer about each.";
  const { done, total } = decided(run);
  return `Working on task ${count(Math.min(done + 1, total))} of ${count(total)}.`;
}

/** A run's tasks by how they ended, as one line: "2 accepted, 1 ambiguous, 1 rejected by the checks". */
export function countsLine(run: Run): string {
  const c = run.counts;
  const parts: [number, string][] = [
    [c.accepted, "accepted"],
    [c.ambiguous, "ambiguous"],
    [c.unsolved, "unsolved"],
    [c.rejected_by_the_checks, "rejected by the checks"],
    [c.not_written, "not written"],
    [c.pending, "not decided yet"],
  ];
  const said = parts.filter(([n]) => n > 0).map(([n, what]) => `${count(n)} ${what}`);
  return said.length > 0 ? said.join(", ") : "No task yet";
}

const ROLE_LABELS: Record<string, string> = {
  designer: "Designer",
  author: "Author",
  solver: "Solver",
  describer: "Describer",
};

/** Roles in the order a run uses them: designer, author, solver, describer. */
export function inRoleOrder<T extends { role: string }>(roles: T[]): T[] {
  const order = Object.keys(ROLE_LABELS);
  return [...roles].sort((a, b) => order.indexOf(a.role) - order.indexOf(b.role));
}

export function roleLabel(role: string): string {
  return ROLE_LABELS[role] ?? role;
}

/** What each role is sent. Fixed by how the engine writes its prompts; the values named are those in the graph. */
export const ROLE_RECEIVES: Record<string, string> = {
  designer:
    "For each task outline: the names of its tables and columns, the stored values it filters on, and the notes people wrote on those tables.",
  author: "The same outline, those tables' columns with their types, and the stored values of their category columns.",
  solver: "The question alone, with a schema of up to ten tables and the stored values of their category columns.",
  describer: "An accepted task's SQL, to say in words what it asks. Its answer decides nothing.",
};

/** Where a role's prompts go. Not known is said as not known. */
export function whereItGoes(role: RunRole): string {
  if (role.local === null || role.local === undefined) return "Not recorded";
  return role.local ? "Stays on this installation (a local model)" : "Sent to the model gateway";
}

/** Where to go to mend each reason a run may not start. */
export function mendLink(code: string, workspaceId: string, connectionId: string): { href: string; label: string } | null {
  const connection = `/w/${workspaceId}/connections/${connectionId}`;
  if (code === "no_graph" || code === "decisions_waiting" || code === "settings_changed") {
    return { href: connection, label: "Go to the connection to build its graph" };
  }
  return null;
}
