// What the audit log's page says: each kind of entry in words, and what was
// recorded with it as text.
//
// An action this page does not know is shown as the application named it,
// never guessed at.

const ACTIONS: Record<string, string> = {
  "connection.added": "Added a connection",
  "connection.changed": "Changed a connection",
  "connection.deleted": "Deleted a connection",
  "connection.tested": "Tested a connection",
  "connection.scope_set": "Chose a connection's tables",
  "connection.build_started": "Started a graph build",
  "connection.build_cancelled": "Cancelled a graph build",
  "graph.join_decided": "Decided about a join",
  "graph.column_decided": "Decided about a column",
  "graph.note_set": "Wrote a note on the graph",
  "invitation.created": "Invited someone",
  "invitation.withdrawn": "Withdrew an invitation",
  "invitation.accepted": "Accepted an invitation",
  "member.added": "Added a member",
  "member.removed": "Left or was removed",
  "member.role_changed": "Changed a role",
  "run.started": "Started a run",
  "run.cancelled": "Cancelled a run",
  "run.carried_on": "Carried a run on",
  "task.reviewed": "Reviewed a task",
  "task.edit_submitted": "Submitted an edit of a task",
  "task.edit_withdrawn": "Withdrew an edit of a task",
  "task.revision_restored": "Restored a revision of a task",
  "task.revalidation_submitted": "Asked for a task to be re-validated",
  "tasks.downloaded": "Downloaded tasks",
  "tasks.check_started": "Started a check of tasks' data",
  "task_set.created": "Made a task set",
  "task_set.changed": "Changed a task set",
  "task_set.deleted": "Deleted a task set",
  "task_set.tasks_added": "Added tasks to a set",
  "task_set.task_removed": "Took a task out of a set",
  "task_set.frozen": "Froze a version of a set",
  "task_set.version_downloaded": "Downloaded a version",
  "task_set.version_exported": "Exported a version as records",
  "evaluation.started": "Started an evaluation",
  "evaluation.cancelled": "Cancelled an evaluation",
  "evaluation.carried_on": "Carried an evaluation on",
  "evaluation.downloaded": "Downloaded an evaluation's results",
  "workspace.created": "Made the workspace",
  "workspace.personal_data_settings_changed": "Changed the personal-data settings",
  "workspace.model_settings_changed": "Changed the models",
  "workspace.run_defaults_changed": "Changed the run defaults",
  "workspace.cost_limit_changed": "Changed the monthly limit on cost",
};

/** Every action this page has words for. A test holds it to the actions the application writes. */
export const KNOWN_ACTIONS = Object.keys(ACTIONS);

export function actionLabel(action: string): string {
  return ACTIONS[action] ?? action;
}

const KINDS: Record<string, string> = {
  members: "Members",
  connections: "Connections",
  graph: "Graph",
  runs: "Runs",
  evaluations: "Evaluations",
  tasks: "Tasks",
  settings: "Settings",
};

/** The kinds the log can be narrowed by, in the order the page offers them. */
export const KIND_VALUES = Object.keys(KINDS);

export function kindLabel(kind: string): string {
  return KINDS[kind] ?? kind;
}

function text(value: unknown): string {
  if (value === null || value === undefined) return "none";
  if (typeof value === "boolean") return value ? "yes" : "no";
  // A list reads as a list, and an object as its pairs, in the order they were kept: read, not parsed.
  if (Array.isArray(value)) {
    if (value.length === 0) return "none";
    const deep = value.some((item) => typeof item === "object" && item !== null);
    return value.map(text).join(deep ? "; " : ", ");
  }
  if (typeof value === "object") {
    const pairs = Object.entries(value as Record<string, unknown>);
    return pairs.length > 0 ? pairs.map(([name, inner]) => `${name.replaceAll("_", " ")} ${text(inner)}`).join(" · ") : "none";
  }
  return String(value);
}

/** What was recorded with an entry, as "name: value" pairs in the order they were kept. */
export function detailPairs(details: Record<string, unknown>): { name: string; value: string }[] {
  return Object.entries(details).map(([name, value]) => ({ name: name.replaceAll("_", " "), value: text(value) }));
}

/** A moment as a person reads it, in UTC, the same in every browser: "8 Dec 2026, 10:00 UTC". */
export function moment(iso: string): string {
  const at = new Date(iso);
  const day = at.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  const clock = at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
  return `${day}, ${clock} UTC`;
}
