// What the graph's pages say about a column and a join, in words. The figures
// are the engine's; a figure it did not have is said to be unknown, never zero.

import type { GraphColumn, GraphJoin } from "@/api/client";
import { count } from "@/lib/connections";

/** A share as a whole percentage: 0.94 is "94%". Just under all is never rounded up to all. */
export function percent(share: number): string {
  const whole = Math.round(share * 100);
  return `${whole === 100 && share < 1 ? 99 : whole}%`;
}

/** Where its pages are, for one connection's graph. Names go in the query string. */
export function graphPath(base: string, page: string, params: Record<string, string> = {}): string {
  const query = new URLSearchParams(params).toString();
  return `${base}${page ? `/${page}` : ""}${query ? `?${query}` : ""}`;
}

const ORIGINS: Record<string, string> = {
  declared: "Declared by the database",
  inferred: "Found by the build",
  recorded: "Added by a person",
};

export function joinOrigin(join: GraphJoin): string {
  return ORIGINS[join.origin] ?? join.origin;
}

/**
 * Whether a join may make a task, and when not, why not. A decision that is
 * not yet in the graph says so: the graph goes on as it was until it is built again.
 */
export function joinUse(join: GraphJoin): string {
  if (join.waiting) {
    if (join.decision === "rejected") return "Rejected by a person; still used until the next build";
    if (join.decision === "confirmed") return "Confirmed by a person; used from the next build";
    if (join.decision === "added") return "Added by a person; measured and used from the next build";
    return "The decision was withdrawn; the graph follows at the next build";
  }
  if (join.status === "rejected") return "Rejected by a person; never used";
  if (join.blocked) return `Not used: ${join.blocked}`;
  if (join.usable) return join.status === "confirmed" ? "Confirmed by a person; used for tasks" : "Used for tasks";
  return "Not used: the evidence is too weak";
}

const EVIDENCE: Record<string, string> = {
  name: "the two columns have the same name",
  "key name": "the column is named for the other table's key",
  values: "their values match, though their names differ",
  person: "a person said so",
};

/** The evidence for a join, as a sentence a person can check. */
export function joinEvidence(join: GraphJoin): string {
  if (join.origin === "declared") return "The database declares it as a foreign key.";
  const from = `${join.from_table}.${join.from_column}`;
  const to = `${join.to_table}.${join.to_column}`;
  const why = EVIDENCE[join.evidence ?? ""] ?? "";
  const proposed = why ? ` Proposed because ${why}.` : "";
  if (join.overlap_from === null || join.overlap_from === undefined) {
    return `It could not be measured, so there are no figures for it.${proposed}`;
  }
  const parts = [`${percent(join.overlap_from)} of ${from}'s values are among ${to}'s`];
  if (join.overlap_to !== null && join.overlap_to !== undefined) {
    parts.push(`${percent(join.overlap_to)} the other way`);
  }
  const unique = join.unique_to ? ` ${to} is unique.` : join.unique_from ? ` ${from} is unique.` : " Neither side is unique.";
  const sample = join.partial ? " Measured on a sample of each side's values." : "";
  return `${parts.join(", ")}.${unique}${sample}${proposed}`;
}

/** What the graph holds of a column's values, or why it holds none. */
export function columnValues(column: GraphColumn): string {
  if (column.excluded) return "Excluded by a person";
  if (column.personal_data) return `Personal data (${markedBy(column.personal_data)}); no values kept`;
  if (column.indexed) {
    return `${count(column.values)} ${column.values === 1 ? "value" : "values"}${column.values_truncated ? ", the most frequent" : ""}`;
  }
  return column.not_indexed_reason ? `Not indexed: ${column.not_indexed_reason}` : "Not indexed";
}

/** "name: email" as "by its name: email"; "person: marked" as "marked by a person". */
export function markedBy(mark: string): string {
  if (mark.startsWith("name:")) return `by its name:${mark.slice(5)}`;
  if (mark.startsWith("values:")) return `by its values:${mark.slice(7)}`;
  return "marked by a person";
}

/** The share of rows read that hold no value, or "unknown" when the column was not profiled. */
export function nullShare(column: GraphColumn): string {
  if (column.rows_read === null || column.rows_read === undefined || column.non_null === null || column.non_null === undefined) {
    return "unknown";
  }
  if (column.rows_read === 0) return "no rows";
  return percent((column.rows_read - column.non_null) / column.rows_read);
}

const COLUMN_DECISIONS: Record<string, string> = {
  excluded: "Excluded by a person",
  included: "Said by a person not to be personal data",
  marked: "Marked as personal data by a person",
};

/** What a person decided about a column, with a word when the graph does not have it yet. */
export function columnDecision(column: GraphColumn): string {
  if (column.decision) {
    return `${COLUMN_DECISIONS[column.decision] ?? column.decision}${column.waiting ? "; takes effect at the next build" : ""}`;
  }
  return column.waiting ? "The decision was withdrawn; the graph follows at the next build" : "";
}

/** "3 decisions are waiting", "1 decision is waiting". */
export function waitingSentence(n: number): string {
  return n === 1 ? "1 decision is not in the graph yet" : `${count(n)} decisions are not in the graph yet`;
}
