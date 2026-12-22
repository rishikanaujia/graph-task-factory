// The one place the application calls the API. Every call goes to this
// application's own origin (/api/...), which forwards it; the session travels
// in an HttpOnly cookie that this code never sees.
//
// Types come from schema.d.ts, which is generated from the API's description
// (npm run api:types) and never written by hand.

import type { components } from "./schema";

export type Account = components["schemas"]["Account"];
export type Me = components["schemas"]["Me"];
export type WorkspaceSummary = components["schemas"]["WorkspaceSummary"];
export type Connection = components["schemas"]["ConnectionOut"];
export type ConnectionTest = components["schemas"]["ConnectionTestOut"];
export type NewConnection = components["schemas"]["ConnectionCreateRequest"];
export type ConnectionChange = components["schemas"]["ConnectionChangeRequest"];
export type Catalogue = components["schemas"]["CatalogueOut"];
export type ListedTable = components["schemas"]["ListedTable"];
export type Scope = components["schemas"]["ScopeOut"];
export type Build = components["schemas"]["BuildOut"];
export type BuildReport = components["schemas"]["BuildReportOut"];
export type GraphBuild = components["schemas"]["GraphBuild"];
export type GraphTables = components["schemas"]["GraphTablesOut"];
export type GraphTable = components["schemas"]["GraphTableOut"];
export type GraphValues = components["schemas"]["GraphValuesOut"];
export type GraphJoins = components["schemas"]["GraphJoinsOut"];
export type GraphSearch = components["schemas"]["GraphSearchOut"];
export type GraphColumn = components["schemas"]["GraphColumnOut"];
export type GraphDescribes = components["schemas"]["GraphDescribesOut"];
export type GraphJoin = components["schemas"]["GraphJoinOut"];
export type GraphNote = components["schemas"]["GraphNoteOut"];
export type Decisions = components["schemas"]["DecisionsOut"];
export type PersonalData = components["schemas"]["PersonalDataOut"];
export type PersonalDataChoice = components["schemas"]["PersonalDataRequest"];
export type Run = components["schemas"]["RunOut"];
export type RunDetail = components["schemas"]["RunDetailOut"];
export type RunTask = components["schemas"]["RunTaskOut"];
export type RunAttempt = components["schemas"]["RunAttemptOut"];
export type RunReadiness = components["schemas"]["RunReadinessOut"];
export type RunRole = components["schemas"]["RunRoleOut"];
export type RunRequest = components["schemas"]["RunRequest"];
export type AuditPage = components["schemas"]["AuditPage"];
export type AuditEntry = components["schemas"]["AuditEntryOut"];
/** What the audit log can be narrowed by. Days are YYYY-MM-DD, in UTC, both included. */
export type AuditFilter = { kind?: string; actor?: string; since?: string; until?: string; limit?: number; offset?: number };
export type Cost = components["schemas"]["CostOut"];
export type Spent = components["schemas"]["SpentOut"];
export type WorkCost = components["schemas"]["WorkCostOut"];
export type RunDefaults = components["schemas"]["RunDefaultsOut"];
export type RunDefaultsChoice = components["schemas"]["RunDefaults"];
export type ModelSettings = components["schemas"]["ModelSettingsOut"];
export type ModelOffer = components["schemas"]["ModelOfferOut"];
export type ModelSettingsChoice = components["schemas"]["ModelSettingsRequest"];
export type Member = components["schemas"]["MemberOut"];
export type MemberList = components["schemas"]["MemberList"];
export type Invitation = components["schemas"]["InvitationOut"];
export type InvitationMade = components["schemas"]["InvitationMade"];
export type InvitationFor = components["schemas"]["InvitationFor"];
export type SignInOptions = components["schemas"]["SignInOptions"];
export type LinkAsked = components["schemas"]["LinkAsked"];
export type LinkFor = components["schemas"]["LinkFor"];
export type LinkUsed = components["schemas"]["LinkUsed"];
export type InvitationAccepted = components["schemas"]["InvitationAccepted"];
export type Evaluation = components["schemas"]["EvaluationOut"];
export type EvaluationDetail = components["schemas"]["EvaluationDetailOut"];
export type EvaluationTask = components["schemas"]["EvaluationTaskOut"];
export type EvaluationTaskDetail = components["schemas"]["EvaluationTaskDetailOut"];
export type EvaluationForm = components["schemas"]["EvaluationFormOut"];
export type EvaluationSolverChoice = components["schemas"]["EvaluationSolverChoice"];
export type EvaluationCompare = components["schemas"]["EvaluationCompareOut"];
export type TaskSetSummary = components["schemas"]["TaskSetSummary"];
export type TaskSet = components["schemas"]["TaskSetOut"];
export type TaskSetCheck = components["schemas"]["TaskSetCheckOut"];
export type TaskSetVersion = components["schemas"]["TaskSetVersionOut"];
export type TaskSummary = components["schemas"]["TaskSummaryOut"];
export type TaskList = components["schemas"]["TaskList"];
export type Task = components["schemas"]["TaskOut"];
export type TaskReviewed = components["schemas"]["TaskReviewedOut"];
export type TaskReview = components["schemas"]["TaskReviewOut"];
export type TaskReviewRequest = components["schemas"]["TaskReviewRequest"];
export type TaskPackage = components["schemas"]["PackageView"];
export type TaskGraph = components["schemas"]["TaskGraphOut"];
export type TaskEdit = components["schemas"]["TaskEditOut"];
export type TaskEditForm = components["schemas"]["TaskEditFormOut"];
export type TaskEditRequest = components["schemas"]["TaskEditRequest"];
export type TaskRevisions = components["schemas"]["TaskRevisionList"];
export type TaskRevisionSummary = components["schemas"]["TaskRevisionSummary"];
export type TaskRevision = components["schemas"]["TaskRevisionOut"];
export type TaskCompare = components["schemas"]["TaskCompareOut"];
export type DataCheck = components["schemas"]["DataCheckOut"];
export type DataCheckList = components["schemas"]["DataCheckList"];
export type TaskDataCheck = components["schemas"]["TaskDataCheckOut"];
/** What a list of tasks can be narrowed by. */
export type TaskFilter = { standing?: string; connection?: string; shape?: string; difficulty?: string; data?: string; limit?: number; offset?: number };
/** A join's two columns, as a decision about it names them. */
export type JoinColumns = Pick<GraphJoin, "from_table" | "from_column" | "to_table" | "to_column">;
export type ValueHome = components["schemas"]["ValueHomeView"];
type ErrorResponse = components["schemas"]["ErrorResponse"];

/** An answer from the API that was not a success. `message` is written for a person. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const UNREACHABLE = "The application could not reach its server. Check your connection and try again.";

async function request<T>(method: "GET" | "POST" | "PATCH" | "PUT" | "DELETE", path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      credentials: "same-origin",
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "unreachable", UNREACHABLE);
  }
  if (response.status === 204) return undefined as T;
  let data: unknown;
  try {
    data = await response.json();
  } catch {
    // Not the API's own answer: a proxy's error page, most likely.
    throw new ApiError(response.status, "unreachable", UNREACHABLE);
  }
  if (!response.ok) {
    const error = (data as Partial<ErrorResponse>).error;
    throw new ApiError(response.status, error?.code ?? "error", error?.message ?? UNREACHABLE);
  }
  return data as T;
}

export const api = {
  me: () => request<Me>("GET", "/api/me"),
  signIn: (email: string, password: string) =>
    request<components["schemas"]["SignedIn"]>("POST", "/api/auth/sign-in", { email, password }),
  signOut: () => request<void>("POST", "/api/auth/sign-out"),
  /** What the sign-in page offers here: the demo, signing up, resetting a password. */
  signInOptions: () => request<SignInOptions>("GET", "/api/auth/options"),
  /** Sign in as the demo account. No password is sent or received. */
  tryTheDemo: () => request<components["schemas"]["SignedIn"]>("POST", "/api/auth/demo"),
  /** Ask for a link to sign up with. The answer is the same whatever the address. */
  signUp: (email: string, name: string) => request<LinkAsked>("POST", "/api/auth/sign-up", { email, name }),
  /** Ask for a link to choose a new password with. The answer is the same whatever the address. */
  forgotPassword: (email: string) => request<LinkAsked>("POST", "/api/auth/forgot", { email }),
  lookAtLink: (token: string) => request<LinkFor>("POST", "/api/auth/link/look", { token }),
  useLink: (token: string, password: string) =>
    request<LinkUsed>("POST", "/api/auth/link/use", { token, password }),
  connections: (workspace: string) =>
    request<components["schemas"]["ConnectionList"]>("GET", `${connections(workspace)}`).then((r) => r.connections),
  connection: (workspace: string, id: string) => request<Connection>("GET", `${connections(workspace)}/${encodeURIComponent(id)}`),
  addConnection: (workspace: string, fields: NewConnection) =>
    request<Connection>("POST", connections(workspace), fields),
  changeConnection: (workspace: string, id: string, changes: ConnectionChange) =>
    request<Connection>("PATCH", `${connections(workspace)}/${encodeURIComponent(id)}`, changes),
  deleteConnection: (workspace: string, id: string) => request<void>("DELETE", `${connections(workspace)}/${encodeURIComponent(id)}`),
  testConnection: (workspace: string, id: string) =>
    request<ConnectionTest>("POST", `${connections(workspace)}/${encodeURIComponent(id)}/tests`),
  connectionTests: (workspace: string, id: string) =>
    request<components["schemas"]["ConnectionTestList"]>("GET", `${connections(workspace)}/${encodeURIComponent(id)}/tests`).then(
      (r) => r.tests,
    ),
  catalogue: (workspace: string, id: string) => request<Catalogue>("GET", `${connections(workspace)}/${encodeURIComponent(id)}/catalogue`),
  scope: (workspace: string, id: string) => request<Scope>("GET", `${connections(workspace)}/${encodeURIComponent(id)}/scope`),
  builds: (workspace: string, id: string) =>
    request<components["schemas"]["BuildList"]>("GET", `${connections(workspace)}/${encodeURIComponent(id)}/builds`).then((r) => r.builds),
  startBuild: (workspace: string, id: string) => request<Build>("POST", `${connections(workspace)}/${encodeURIComponent(id)}/builds`),
  cancelBuild: (workspace: string, id: string, build: string) =>
    request<Build>("POST", `${connections(workspace)}/${encodeURIComponent(id)}/builds/${encodeURIComponent(build)}/cancel`),
  graphTables: (workspace: string, id: string) => request<GraphTables>("GET", graph(workspace, id, "tables")),
  graphTable: (workspace: string, id: string, name: string) =>
    request<GraphTable>("GET", graph(workspace, id, "table", { name })),
  graphValues: (workspace: string, id: string, table: string, column: string, offset: number) =>
    request<GraphValues>("GET", graph(workspace, id, "values", { table, column, offset: String(offset) })),
  graphJoins: (workspace: string, id: string, table?: string) =>
    request<GraphJoins>("GET", graph(workspace, id, "joins", table ? { table } : {})),
  graphSearch: (workspace: string, id: string, q: string) =>
    request<GraphSearch>("GET", graph(workspace, id, "search", { q })),
  decisions: (workspace: string, id: string) => request<Decisions>("GET", graph(workspace, id, "decisions")),
  /** Confirm or reject a join; `null` withdraws what was decided. */
  decideJoin: (workspace: string, id: string, join: JoinColumns, decision: "confirmed" | "rejected" | null) =>
    request<Decisions>("PUT", graph(workspace, id, "joins/decision"), { ...columnsOf(join), decision }),
  addJoin: (workspace: string, id: string, join: JoinColumns) =>
    request<Decisions>("POST", graph(workspace, id, "joins"), columnsOf(join)),
  /** Exclude, include or mark a column; `null` withdraws what was decided. */
  decideColumn: (
    workspace: string,
    id: string,
    table: string,
    column: string,
    decision: "excluded" | "included" | "marked" | null,
  ) => request<Decisions>("PUT", graph(workspace, id, "columns/decision"), { table, column, decision }),
  /** Reject the column the graph links as saying what a code column's codes mean; `null` withdraws that. */
  decideDescription: (
    workspace: string,
    id: string,
    pair: { table: string; code: string; description: string },
    decision: "rejected" | null,
  ) => request<Decisions>("PUT", graph(workspace, id, "descriptions/decision"), { ...pair, decision }),
  /** Set the note on a table (`column` empty) or on a column; an empty text removes it. */
  writeNote: (workspace: string, id: string, table: string, column: string, text: string) =>
    request<Decisions>("PUT", graph(workspace, id, "notes"), { table, column, text }),
  personalData: (workspace: string) =>
    request<PersonalData>("GET", `/api/workspaces/${encodeURIComponent(workspace)}/settings/personal-data`),
  setPersonalData: (workspace: string, chosen: PersonalDataChoice) =>
    request<PersonalData>("PUT", `/api/workspaces/${encodeURIComponent(workspace)}/settings/personal-data`, chosen),
  workspaceRuns: (workspace: string) =>
    request<components["schemas"]["RunList"]>("GET", `/api/workspaces/${encodeURIComponent(workspace)}/runs`).then(
      (r) => r.runs,
    ),
  runs: (workspace: string, id: string) =>
    request<components["schemas"]["RunList"]>("GET", runs(workspace, id)).then((r) => r.runs),
  runReadiness: (workspace: string, id: string) => request<RunReadiness>("GET", `${runs(workspace, id)}/readiness`),
  run: (workspace: string, id: string, run: string) =>
    request<RunDetail>("GET", `${runs(workspace, id)}/${encodeURIComponent(run)}`),
  startRun: (workspace: string, id: string, asked: RunRequest) =>
    request<RunDetail>("POST", runs(workspace, id), asked),
  cancelRun: (workspace: string, id: string, run: string) =>
    request<RunDetail>("POST", `${runs(workspace, id)}/${encodeURIComponent(run)}/cancel`),
  carryOnRun: (workspace: string, id: string, run: string) =>
    request<RunDetail>("POST", `${runs(workspace, id)}/${encodeURIComponent(run)}/carry-on`),
  tasks: (workspace: string, filter: TaskFilter = {}) => {
    const asked = Object.entries(filter).filter(([, value]) => value !== undefined && value !== "");
    const query = new URLSearchParams(asked.map(([key, value]) => [key, String(value)])).toString();
    return request<TaskList>("GET", `${tasks(workspace)}${query ? `?${query}` : ""}`);
  },
  task: (workspace: string, id: string) => request<Task>("GET", `${tasks(workspace)}/${encodeURIComponent(id)}`),
  reviewTask: (workspace: string, id: string, review: TaskReviewRequest) =>
    request<TaskReviewed>("PUT", `${tasks(workspace)}/${encodeURIComponent(id)}/review`, review),
  /** A connection's latest checks of whether its tasks still return their results, and whether one may start. */
  dataChecks: (workspace: string, connection: string) =>
    request<DataCheckList>("GET", `${connections(workspace)}/${encodeURIComponent(connection)}/data-checks`),
  startDataCheck: (workspace: string, connection: string) =>
    request<DataCheck>("POST", `${connections(workspace)}/${encodeURIComponent(connection)}/data-checks`),
  dataCheck: (workspace: string, connection: string, check: string) =>
    request<DataCheck>(
      "GET",
      `${connections(workspace)}/${encodeURIComponent(connection)}/data-checks/${encodeURIComponent(check)}`,
    ),
  /** Check one task again: run its reference SQL on the database as it is now. */
  checkTaskData: (workspace: string, id: string) =>
    request<DataCheck>("POST", `${tasks(workspace)}/${encodeURIComponent(id)}/data-check`),
  /** Re-validate a stale task: its own title, question and SQL through the checks, on the data as it is now. */
  revalidateTask: (workspace: string, id: string) =>
    request<TaskEdit>("POST", `${tasks(workspace)}/${encodeURIComponent(id)}/revalidation`),
  taskEditForm: (workspace: string, id: string) =>
    request<TaskEditForm>("GET", `${tasks(workspace)}/${encodeURIComponent(id)}/edit-form`),
  /** Ask for a task to become this title, question and SQL. The task changes only if every check passes. */
  submitTaskEdit: (workspace: string, id: string, edit: TaskEditRequest) =>
    request<TaskEdit>("POST", `${tasks(workspace)}/${encodeURIComponent(id)}/edits`, edit),
  taskEdits: (workspace: string, id: string) =>
    request<{ edits: TaskEdit[] }>("GET", `${tasks(workspace)}/${encodeURIComponent(id)}/edits`).then((found) => found.edits),
  taskEdit: (workspace: string, id: string, edit: string) =>
    request<TaskEdit>("GET", `${tasks(workspace)}/${encodeURIComponent(id)}/edits/${encodeURIComponent(edit)}`),
  withdrawTaskEdit: (workspace: string, id: string, edit: string) =>
    request<TaskEdit>("POST", `${tasks(workspace)}/${encodeURIComponent(id)}/edits/${encodeURIComponent(edit)}/withdraw`),
  taskRevisions: (workspace: string, id: string) =>
    request<TaskRevisions>("GET", `${tasks(workspace)}/${encodeURIComponent(id)}/revisions`),
  taskRevision: (workspace: string, id: string, number: string) =>
    request<TaskRevision>("GET", `${tasks(workspace)}/${encodeURIComponent(id)}/revisions/${encodeURIComponent(number)}`),
  compareTaskRevisions: (workspace: string, id: string, number: string, other: string) =>
    request<TaskCompare>(
      "GET",
      `${tasks(workspace)}/${encodeURIComponent(id)}/revisions/${encodeURIComponent(number)}/compare/${encodeURIComponent(other)}`,
    ),
  /** Make an earlier revision the task as it stands. Nothing is checked and no revision is added. */
  restoreTaskRevision: (workspace: string, id: string, number: number) =>
    request<TaskRevisions>("POST", `${tasks(workspace)}/${encodeURIComponent(id)}/revisions/${number}/restore`),
  /** A task's package as an archive. It holds reference SQL and result rows. */
  downloadTask: (workspace: string, id: string) => download(`${tasks(workspace)}/${encodeURIComponent(id)}/download`),
  /** The packages of a connection's approved tasks, as one archive. */
  downloadApproved: (workspace: string, id: string) =>
    download(`${connections(workspace)}/${encodeURIComponent(id)}/tasks/download`),
  auditLog: (workspace: string, filter: AuditFilter = {}) => {
    const asked = Object.entries(filter).filter(([, value]) => value !== undefined && value !== "");
    const query = new URLSearchParams(asked.map(([key, value]) => [key, String(value)])).toString();
    return request<AuditPage>("GET", `/api/workspaces/${encodeURIComponent(workspace)}/audit${query ? `?${query}` : ""}`);
  },
  /** What the workspace's model work came to, its monthly limit, and the prices in force. */
  cost: (workspace: string) => request<Cost>("GET", `/api/workspaces/${encodeURIComponent(workspace)}/cost`),
  /** Set the monthly limit as text, or remove it with null. Owners only. */
  setCostLimit: (workspace: string, limit: string | null) =>
    request<Cost>("PUT", `/api/workspaces/${encodeURIComponent(workspace)}/cost/limit`, { limit }),
  runDefaults: (workspace: string) => request<RunDefaults>("GET", `${settings(workspace)}/run-defaults`),
  setRunDefaults: (workspace: string, chosen: RunDefaultsChoice) =>
    request<RunDefaults>("PUT", `${settings(workspace)}/run-defaults`, chosen),
  modelSettings: (workspace: string) => request<ModelSettings>("GET", `${settings(workspace)}/models`),
  setModelSettings: (workspace: string, chosen: ModelSettingsChoice) =>
    request<ModelSettings>("PUT", `${settings(workspace)}/models`, chosen),
  /** Ask the runner to list again what each provider offers. It does so when it is free. */
  refreshModels: (workspace: string) => request<ModelSettings>("POST", `${settings(workspace)}/models/refresh`),
  /** The members, and for an owner the invitations that are waiting. */
  members: (workspace: string) => request<MemberList>("GET", members(workspace)),
  setMemberRole: (workspace: string, user: string, role: string) =>
    request<MemberList>("PUT", `${members(workspace)}/${encodeURIComponent(user)}`, { role }),
  /** Invite an address. The answer has the link, which no later answer has. */
  invite: (workspace: string, email: string, role: string) =>
    request<InvitationMade>("POST", invitations(workspace), { email, role }),
  withdrawInvitation: (workspace: string, id: string) =>
    request<void>("DELETE", `${invitations(workspace)}/${encodeURIComponent(id)}`),
  /** What an invitation is for. The token goes in the body, never in an address. */
  lookAtInvitation: (token: string) => request<InvitationFor>("POST", "/api/invitations/look", { token }),
  acceptInvitation: (token: string, account?: { name: string; password: string }) =>
    request<InvitationAccepted>("POST", "/api/invitations/accept", { token, ...(account ?? {}) }),
  /** Take a member out of the workspace; with one's own id, leave it. */
  removeMember: (workspace: string, user: string) =>
    request<void>("DELETE", `${members(workspace)}/${encodeURIComponent(user)}`),
  /** The workspace's evaluations, newest first; of one version of a set when both are named. */
  evaluations: (workspace: string, of?: { set: string; version: number | string }) =>
    request<components["schemas"]["EvaluationList"]>(
      "GET",
      `${evaluations(workspace)}${of ? `?task_set=${encodeURIComponent(of.set)}&version=${encodeURIComponent(String(of.version))}` : ""}`,
    ).then((r) => r.evaluations),
  evaluation: (workspace: string, id: string) =>
    request<EvaluationDetail>("GET", `${evaluations(workspace)}/${encodeURIComponent(id)}`),
  /** One task's attempts in full, by its place in the version. */
  evaluationTask: (workspace: string, id: string, place: number) =>
    request<EvaluationTaskDetail>("GET", `${evaluations(workspace)}/${encodeURIComponent(id)}/tasks/${place}`),
  evaluationForm: (workspace: string, set: string, version: string) =>
    request<EvaluationForm>("GET", `${versionOf(workspace, set, version)}/evaluation-form`),
  startEvaluation: (workspace: string, set: string, version: string, solvers: EvaluationSolverChoice[]) =>
    request<EvaluationDetail>("POST", `${versionOf(workspace, set, version)}/evaluations`, { solvers }),
  cancelEvaluation: (workspace: string, id: string) =>
    request<EvaluationDetail>("POST", `${evaluations(workspace)}/${encodeURIComponent(id)}/cancel`),
  carryOnEvaluation: (workspace: string, id: string) =>
    request<EvaluationDetail>("POST", `${evaluations(workspace)}/${encodeURIComponent(id)}/carry-on`),
  /** evaluation.json: figures and every attempt. No reference SQL and no result rows. */
  downloadEvaluation: (workspace: string, id: string) =>
    download(`${evaluations(workspace)}/${encodeURIComponent(id)}/download`),
  compareEvaluations: (workspace: string, id: string, other: string) =>
    request<EvaluationCompare>(
      "GET",
      `${evaluations(workspace)}/${encodeURIComponent(id)}/compare/${encodeURIComponent(other)}`,
    ),
  taskSets: (workspace: string) =>
    request<components["schemas"]["TaskSetList"]>("GET", taskSets(workspace)).then((r) => r.sets),
  taskSet: (workspace: string, id: string) => request<TaskSet>("GET", `${taskSets(workspace)}/${encodeURIComponent(id)}`),
  createTaskSet: (workspace: string, connection: string, name: string, note: string) =>
    request<TaskSet>("POST", taskSets(workspace), { connection_id: connection, name, note }),
  changeTaskSet: (workspace: string, id: string, name: string, note: string) =>
    request<TaskSet>("PATCH", `${taskSets(workspace)}/${encodeURIComponent(id)}`, { name, note }),
  deleteTaskSet: (workspace: string, id: string) =>
    request<void>("DELETE", `${taskSets(workspace)}/${encodeURIComponent(id)}`),
  /** Add approved tasks of the set's connection. All of them or none. */
  addToTaskSet: (workspace: string, id: string, tasks: string[]) =>
    request<TaskSet>("PUT", `${taskSets(workspace)}/${encodeURIComponent(id)}/tasks`, { task_ids: tasks }),
  removeFromTaskSet: (workspace: string, id: string, task: string) =>
    request<TaskSet>("DELETE", `${taskSets(workspace)}/${encodeURIComponent(id)}/tasks/${encodeURIComponent(task)}`),
  /** Look at a set's tasks before freezing: can each package be read, has its data changed. */
  checkTaskSet: (workspace: string, id: string) =>
    request<TaskSetCheck>("GET", `${taskSets(workspace)}/${encodeURIComponent(id)}/check`),
  /** Make the set's next version, which never changes. */
  freezeTaskSet: (workspace: string, id: string, note: string) =>
    request<TaskSetVersion>("POST", `${taskSets(workspace)}/${encodeURIComponent(id)}/freeze`, { note }),
  taskSetVersion: (workspace: string, id: string, number: string) =>
    request<TaskSetVersion>(
      "GET",
      `${taskSets(workspace)}/${encodeURIComponent(id)}/versions/${encodeURIComponent(number)}`,
    ),
  /** A version's packages and version.json. It holds reference SQL and result rows. */
  downloadTaskSetVersion: (workspace: string, id: string, number: number) =>
    download(`${taskSets(workspace)}/${encodeURIComponent(id)}/versions/${number}/download`),
  /** A version as benchmark-style records. What is left out is absent from the file, and the file says so. */
  exportTaskSetVersion: (
    workspace: string,
    id: string,
    number: number,
    choices: { format: string; sql: boolean; results: boolean; dbId: string },
  ) => {
    const asked = new URLSearchParams({ format: choices.format, sql: String(choices.sql), results: String(choices.results) });
    if (choices.dbId) asked.set("db_id", choices.dbId);
    return download(`${taskSets(workspace)}/${encodeURIComponent(id)}/versions/${number}/export?${asked.toString()}`);
  },
  setScope: (workspace: string, id: string, tables: string[]) =>
    request<Scope>("PUT", `${connections(workspace)}/${encodeURIComponent(id)}/scope`, { tables }),
};

function connections(workspace: string): string {
  return `/api/workspaces/${encodeURIComponent(workspace)}/connections`;
}

function settings(workspace: string): string {
  return `/api/workspaces/${encodeURIComponent(workspace)}/settings`;
}

function invitations(workspace: string): string {
  return `/api/workspaces/${encodeURIComponent(workspace)}/invitations`;
}

function members(workspace: string): string {
  return `/api/workspaces/${encodeURIComponent(workspace)}/members`;
}

function evaluations(workspace: string): string {
  return `/api/workspaces/${encodeURIComponent(workspace)}/evaluations`;
}

function versionOf(workspace: string, set: string, version: string): string {
  return `${taskSets(workspace)}/${encodeURIComponent(set)}/versions/${encodeURIComponent(version)}`;
}

function taskSets(workspace: string): string {
  return `/api/workspaces/${encodeURIComponent(workspace)}/task-sets`;
}

function tasks(workspace: string): string {
  return `/api/workspaces/${encodeURIComponent(workspace)}/tasks`;
}

/** A file from the API: its bytes, and the name the API gave it. A refusal is thrown as any other is. */
export type Download = { blob: Blob; name: string };

async function download(path: string): Promise<Download> {
  let response: Response;
  try {
    // The header says the application asked: the API refuses a download a link from elsewhere set off.
    response = await fetch(path, { method: "GET", credentials: "same-origin", headers: { "x-gtf-download": "1" } });
  } catch {
    throw new ApiError(0, "unreachable", UNREACHABLE);
  }
  if (!response.ok) {
    let error: Partial<ErrorResponse>["error"];
    try {
      error = ((await response.json()) as Partial<ErrorResponse>).error;
    } catch {
      error = undefined;
    }
    throw new ApiError(response.status, error?.code ?? "error", error?.message ?? UNREACHABLE);
  }
  // The name is the API's own, made of letters, digits and hyphens; anything else falls back to a plain one.
  const named = /filename="([A-Za-z0-9._-]+)"/.exec(response.headers.get("content-disposition") ?? "");
  return { blob: await response.blob(), name: named?.[1] ?? "tasks.zip" };
}

function runs(workspace: string, id: string): string {
  return `${connections(workspace)}/${encodeURIComponent(id)}/runs`;
}

/** A question about a connection's graph. Names go in the query string: they may hold any character. */
function graph(workspace: string, id: string, question: string, params: Record<string, string> = {}): string {
  const query = new URLSearchParams(params).toString();
  return `${connections(workspace)}/${encodeURIComponent(id)}/graph/${question}${query ? `?${query}` : ""}`;
}

function columnsOf(join: JoinColumns): JoinColumns {
  return {
    from_table: join.from_table,
    from_column: join.from_column,
    to_table: join.to_table,
    to_column: join.to_column,
  };
}
