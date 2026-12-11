// What the export form says: each format in a line, and, before anything is
// exported, exactly what the file will hold and what it will not.
//
// The formats use the field names of benchmarks' records. They are never
// called those benchmarks: no database is shipped, and the SQL is for the
// database it was validated on.

import { tasksCount } from "@/lib/tasks";

export const EXPORT_FORMATS = [
  { value: "records", label: "Records", about: "Everything that can be said of a task in a line, in this product's own field names." },
  { value: "bird", label: "BIRD's field names", about: "question_id, db_id, question, evidence (always empty), SQL, difficulty." },
  { value: "spider", label: "Spider's field names", about: "db_id, question, query. Spider's parsed forms of a query are not included." },
] as const;

export type ExportFormat = (typeof EXPORT_FORMATS)[number]["value"];

export type ExportChoices = { format: ExportFormat; sql: boolean; results: boolean; dbId: string };

/** Whether a name for the database can go into an export: empty for the database's own, or a plain word. */
export function dbIdProblem(dbId: string): string {
  if (dbId === "" || /^[A-Za-z0-9_-]{1,64}$/.test(dbId)) return "";
  return "A database name in an export is letters, digits, hyphens and underscores, at most 64.";
}

/**
 * What the file will hold, and what it will not, in two sentences: "The
 * questions of 3 tasks and a description of the tables they read. No
 * reference SQL and no expected results."
 */
export function exportHolds(tasks: number, choices: Pick<ExportChoices, "sql" | "results">): string {
  const held = ["questions", ...(choices.sql ? ["reference SQL"] : []), ...(choices.results ? ["expected results"] : [])];
  const list = held.length === 1 ? held[0] : `${held.slice(0, -1).join(", ")} and ${held.at(-1)}`;
  const left = [...(choices.sql ? [] : ["reference SQL"]), ...(choices.results ? [] : ["expected results"])];
  const without = left.length === 0 ? "Nothing is left out." : `No ${left.join(" and no ")}.`;
  return `The ${list} of ${tasksCount(tasks)}, and a description of the tables they read. ${without}`;
}

/** What a holder of the file should know about what is in it. */
export function exportCaution(choices: Pick<ExportChoices, "results">): string {
  return choices.results
    ? "The expected results are rows from the database."
    : "A question may still name a value stored in the database.";
}
