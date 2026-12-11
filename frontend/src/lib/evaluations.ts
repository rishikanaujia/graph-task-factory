// What the evaluation screens say: how a solver is named, what a figure is,
// and how a task stands in an evaluation.
//
// A figure is always "solved n of m judged": tasks solved, of the tasks that
// could be judged, one attempt each. It is never called a model's accuracy.

import type { Evaluation } from "@/api/client";
import { count } from "@/lib/connections";

type Solver = Evaluation["solvers"][number];

const WAYS: Record<string, { label: string; about: string }> = {
  "schema only": { label: "Schema only", about: "Ten tables chosen by the words they share with the question" },
  "schema with values": { label: "Schema with values", about: "The same tables, with the stored values of category columns" },
  grounded: { label: "Grounded", about: "The tables the graph finds for the question, with values and what grounding found" },
};

export function wayLabel(show: string): string {
  return WAYS[show]?.label ?? show;
}

export function wayAbout(show: string): string {
  return WAYS[show]?.about ?? "";
}

/** A solver by name: how it is shown the database, and the model that writes its SQL. */
export function solverName(solver: Pick<Solver, "show" | "model">): string {
  return `${wayLabel(solver.show)}, ${solver.model}`;
}

/** "2 of 3": tasks solved, of the judged tasks attempted so far. */
export function figure(solver: Pick<Solver, "solved" | "attempted">): string {
  return `${count(solver.solved)} of ${count(solver.attempted)}`;
}

/** Whether an evaluation may still change by itself: waiting, at work, or interrupted and able to be carried on. */
export function evaluationUnderWay(evaluation: Pick<Evaluation, "status"> | null | undefined): boolean {
  return (
    !!evaluation &&
    (evaluation.status === "queued" || evaluation.status === "running" || evaluation.status === "interrupted")
  );
}

/** Where an evaluation has got to, in a sentence. Empty once it has ended. */
export function whereItIs(evaluation: Evaluation): string {
  if (evaluation.status === "queued") return "Waiting for a runner to take it.";
  if (evaluation.status === "interrupted") {
    return "It stopped being heard from. What was decided is kept; carrying it on asks only what has no answer yet.";
  }
  if (evaluation.status !== "running") return "";
  if (evaluation.stage === "checking") return "Checking every package against the version's record.";
  return `${count(evaluation.tasks - evaluation.pending)} of ${count(evaluation.tasks)} tasks looked at.`;
}

/** "3 judged; 1 not judged": how the version's tasks stand in an evaluation. */
export function judgedLine(evaluation: Pick<Evaluation, "judged" | "not_judged" | "pending">): string {
  const parts = [`${count(evaluation.judged)} judged`];
  if (evaluation.not_judged > 0) parts.push(`${count(evaluation.not_judged)} not judged`);
  if (evaluation.pending > 0) parts.push(`${count(evaluation.pending)} not looked at yet`);
  return parts.join("; ");
}

const STANDINGS: Record<string, string> = {
  pending: "Not looked at yet",
  judged: "Judged",
  not_judged: "Not judged",
};

export function standingLabel(standing: string): string {
  return STANDINGS[standing] ?? standing;
}
