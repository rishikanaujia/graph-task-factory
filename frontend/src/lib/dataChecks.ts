// What the screens say about a task's data: whether its reference SQL still
// returned its recorded result when it was last checked.
//
// "Still answers" is true as of when it was checked, and the page always says
// when. A task that still answers is never called correct or up to date. "Stale"
// is always said with its reason. A check that could not be made is "not
// checked", never "stale".

import type { DataCheck } from "@/api/client";
import { ago, count } from "@/lib/connections";

export const DATA_STANDINGS = [
  { value: "answers", label: "Still answers" },
  { value: "stale", label: "Stale" },
  { value: "not_checked", label: "Not checked" },
] as const;

export function dataLabel(standing: string): string {
  return DATA_STANDINGS.find((s) => s.value === standing)?.label ?? standing;
}

export function dataLook(standing: string): "ok" | "failed" | "none" {
  if (standing === "answers") return "ok";
  return standing === "stale" ? "failed" : "none";
}

/** How a task's data stands, with when: "Still answered when checked 3 hours ago". */
export function dataWhen(of: { data: string; data_checked_at?: string | null }): string {
  if (!of.data_checked_at || of.data === "not_checked") return "No check has been made of this revision.";
  const when = ago(of.data_checked_at);
  return of.data === "stale" ? `Found stale when checked ${when}.` : `Still answered when checked ${when}.`;
}

/** Whether a check is waiting or running, so that its page asks about it again. */
export function checkUnderWay(check: Pick<DataCheck, "status">): boolean {
  return check.status === "queued" || check.status === "running";
}

function tasks(n: number): string {
  return n === 1 ? "1 task" : `${count(n)} tasks`;
}

/**
 * What a check has found, in a sentence: "Checked 3 tasks: 2 still answer, 1
 * is stale." A check that could not learn anything of a task says so.
 */
export function checkSays(check: DataCheck): string {
  const decided = check.answers + check.stale + check.not_checked;
  if (check.status === "queued") return "Waiting for the builder, which may be building a graph.";
  if (check.status === "running") {
    return check.tasks === null || check.tasks === undefined
      ? "Checking."
      : `Checking: ${count(decided)} of ${tasks(check.tasks)} looked at.`;
  }
  const found = [
    `${count(check.answers)} still ${check.answers === 1 ? "answers" : "answer"}`,
    `${count(check.stale)} ${check.stale === 1 ? "is" : "are"} stale`,
    ...(check.not_checked > 0 ? [`${count(check.not_checked)} could not be checked`] : []),
  ].join(", ");
  if (check.status === "failed") {
    return decided > 0 ? `The check did not finish. ${check.stopped} Before that: ${found}.` : check.stopped;
  }
  return `Checked ${tasks(decided)}: ${found}.`;
}

/** Who or what asked for a check. */
export function checkAskedBy(check: Pick<DataCheck, "origin" | "requested_by">): string {
  if (check.origin === "build") return "after the graph was built";
  return `asked for by ${check.requested_by ?? "someone since removed"}`;
}
