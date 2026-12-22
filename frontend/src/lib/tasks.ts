// What the task screens say: how a task stands in review, why one was
// rejected, and how the part of the graph it uses stands now.
//
// A task that a person turned down is "Rejected in review", never just
// "rejected": that is a different thing from a task the checks rejected, which
// never became a task at all. An approved task is called approved, never
// correct: review is a person's judgement, and the checks are evidence.

import type { Download, Task, TaskSummary } from "@/api/client";
import { count } from "@/lib/connections";

export const STANDINGS = [
  { value: "waiting", label: "Waiting for review" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected in review" },
] as const;

export function standingLabel(standing: string): string {
  return STANDINGS.find((s) => s.value === standing)?.label ?? standing;
}

export function standingLook(standing: string): "ok" | "failed" | "testing" {
  if (standing === "approved") return "ok";
  return standing === "rejected" ? "failed" : "testing";
}

const REASONS: Record<string, string> = {
  sql_wrong: "The SQL does not answer the question",
  question_unclear: "The question is unclear or can be read another way",
  trivial: "The question is trivial, or nobody would ask it",
  reveals: "It reveals something it should not",
  other: "Another reason",
};

/** A rejection's reason in words. One this page does not know is shown as the API named it. */
export function reasonLabel(reason: string): string {
  return REASONS[reason] ?? reason;
}

/** Of the tasks reviewed, how many were approved: "3 of 4 reviewed tasks approved". Empty when none is reviewed. */
export function shareApproved(counts: { approved: number; rejected: number }): string {
  const reviewed = counts.approved + counts.rejected;
  if (reviewed === 0) return "";
  return `${count(counts.approved)} of ${count(reviewed)} reviewed ${reviewed === 1 ? "task" : "tasks"} approved`;
}

/** A cell of a result as text. What the database returned as no value is said, not left blank. */
export function cellText(value: unknown): { text: string; none: boolean } {
  if (value === null || value === undefined) return { text: "null", none: true };
  return { text: typeof value === "object" ? JSON.stringify(value) : String(value), none: false };
}

/** How much of a result is on the page: "5 rows" or "The first 200 of 1,234 rows; the rest are in the download". */
export function rowsShown(shown: number, total: number): string {
  if (total === 0) return "The reference SQL returned no rows.";
  if (shown >= total) return `${count(total)} ${total === 1 ? "row" : "rows"}.`;
  return `The first ${count(shown)} of ${count(total)} rows. The whole result is in the download.`;
}

/**
 * What a reviewer should know before deciding, each as a sentence: tables
 * whose data has changed, joins since rejected or gone. Empty when there is
 * nothing to say.
 */
export function cautions(task: Task): string[] {
  const said: string[] = [];
  if (task.package === null || task.package === undefined) {
    said.push(task.package_problem || "This task's package could not be read.");
    return said;
  }
  const graph = task.graph;
  if (!graph) return said;
  const changed = graph.tables.filter((t) => t.state === "changed" || t.state === "not_in_graph");
  if (changed.length > 0) {
    said.push(
      `The data may have changed since this task was validated: ${changed.map((t) => `${t.name} (${lower(t.detail)})`).join("; ")}. Its expected result may no longer be what the SQL returns.`,
    );
  }
  for (const join of graph.joins) {
    const named = `${join.from_table}.${join.from_column} = ${join.to_table}.${join.to_column}`;
    if (join.decision === "rejected") {
      said.push(`A person has since rejected the join ${named}, which this task follows.`);
    } else if (!join.in_graph) {
      said.push(`The join ${named}, which this task follows, is not in the graph now.`);
    } else if (join.usable === false) {
      said.push(`The join ${named}, which this task follows, would not be used for tasks today.`);
    }
  }
  return said;
}

function lower(sentence: string): string {
  const text = sentence.replace(/\.$/, "");
  return text.length > 0 ? text[0]!.toLowerCase() + text.slice(1) : text;
}

const TABLE_STATES: Record<string, string> = {
  unchanged: "As it was",
  changed: "Changed",
  not_in_graph: "Not in the graph now",
  not_known: "Not known",
};

export function tableStateLabel(state: string): string {
  return TABLE_STATES[state] ?? state;
}

/** A facet's name as the engine has it, made readable: value_ambiguity -> "Value ambiguity". */
export function facetLabel(name: string): string {
  const words = name.replaceAll("_", " ");
  return words.length > 0 ? words[0]!.toUpperCase() + words.slice(1) : words;
}

export function facetValue(value: unknown): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return cellText(value).text;
}

const FILTER_KINDS: Record<string, string> = {
  equals: "Equals",
  one_of: "One of",
  not: "Left out",
  flag: "Flag",
};

/** How an outline's filter compares its column (docs/product/R17.md). A package from before kinds is "equals". */
export function filterKind(kind: string | null | undefined): string {
  return FILTER_KINDS[kind ?? "equals"] ?? kind ?? "Equals";
}

/** The stored values a filter compares with: a list's every value; for a flag or any other, its one value. */
export function filterValues(filter: {
  kind?: string | null;
  value: string;
  others?: string[] | null;
  lookup?: string | null;
  means?: string | null;
}): string {
  if (filter.kind === "one_of") return [filter.value, ...(filter.others ?? [])].join(", ");
  // A code read through its lookup says what it stands for (docs/product/R17.md).
  if (filter.lookup === "code" && filter.means) return `${filter.value}, meaning ${filter.means}`;
  if (filter.lookup === "meaning" && filter.means) return `${filter.value}, for the code ${filter.means}`;
  return filter.value;
}

/** Hand a downloaded file to the browser to keep. The address made for it is let go straight after. */
export function save(file: Download): void {
  const address = URL.createObjectURL(file.blob);
  const link = document.createElement("a");
  link.href = address;
  link.download = file.name;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(address);
}

/** "Approved by Ada 3 minutes ago", for a list's line under a task. */
export function reviewedBy(task: Pick<TaskSummary, "standing" | "reviewed_by">): string {
  if (task.standing === "waiting") return "";
  return task.reviewed_by ? `by ${task.reviewed_by}` : "by someone since removed";
}

const DATA_STATES: Record<string, string> = {
  unchanged: "As it was",
  changed: "Changed",
  not_known: "Not known",
};

/** Whether a task's data has changed since it was validated, as far as the graph knows. */
export function dataStateLabel(state: string): string {
  return DATA_STATES[state] ?? state;
}

/** A fingerprint shortened for a list: enough to tell two apart at a glance. The whole of it is on the version. */
export function shortFingerprint(fingerprint: string): string {
  return fingerprint.length > 12 ? `${fingerprint.slice(0, 12)}…` : fingerprint;
}

/** "3 tasks", "1 task". */
export function tasksCount(n: number): string {
  return n === 1 ? "1 task" : `${count(n)} tasks`;
}
