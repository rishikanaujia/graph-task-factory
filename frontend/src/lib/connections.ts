// What the connection screens say: the name of each database type, each way a
// test can end, and how long ago something happened. The API's own sentence is
// always shown beside these; they are the short labels.

import type { Build, Connection, ConnectionTest } from "@/api/client";

export const DATABASE_TYPES = [
  { value: "postgresql", label: "PostgreSQL", port: 5432 },
  { value: "mysql", label: "MySQL", port: 3306 },
] as const;

export function typeLabel(type: string): string {
  return DATABASE_TYPES.find((t) => t.value === type)?.label ?? type;
}

export function defaultPort(type: string): number {
  return DATABASE_TYPES.find((t) => t.value === type)?.port ?? 5432;
}

const OUTCOMES: Record<string, string> = {
  ok: "Connected",
  name_not_found: "Host name not found",
  no_answer: "No answer",
  not_encrypted: "Not encrypted",
  sign_in_refused: "Sign-in refused",
  not_found: "Database or schema not found",
  too_long: "Took too long",
  nothing_readable: "Nothing to read",
  address_not_allowed: "Address not allowed",
  bad_address: "Address not usable",
  secret_unreadable: "Password could not be opened",
  not_picked_up: "Not picked up",
  did_not_finish: "Did not finish",
  could_not_be_queued: "Could not be started",
};

export type TestState = "none" | "testing" | "ok" | "failed";

export function testState(test: ConnectionTest | null | undefined): TestState {
  if (!test) return "none";
  if (test.status === "queued" || test.status === "running") return "testing";
  return test.status === "succeeded" ? "ok" : "failed";
}

/** A few words for how a test stands. A way of failing this page does not know is "Failed", never a guess. */
export function testLabel(test: ConnectionTest | null | undefined): string {
  const state = testState(test);
  if (state === "none") return "Not tested";
  if (state === "testing") return "Testing";
  return OUTCOMES[test?.outcome ?? ""] ?? (state === "ok" ? "Connected" : "Failed");
}

/** Yes, no, or not known: a value the API could not tell is never shown as no. */
export function known(value: boolean | null | undefined): string {
  if (value === null || value === undefined) return "Not known";
  return value ? "Yes" : "No";
}

const UNITS: [number, string][] = [
  [60, "second"],
  [60, "minute"],
  [24, "hour"],
  [Number.POSITIVE_INFINITY, "day"],
];

/** "3 minutes ago". `now` is passed in by tests. */
export function ago(iso: string, now: number = Date.now()): string {
  let amount = Math.max(0, Math.floor((now - new Date(iso).getTime()) / 1000));
  if (amount < 5) return "just now";
  for (const [size, unit] of UNITS) {
    if (amount < size) return `${amount} ${unit}${amount === 1 ? "" : "s"} ago`;
    amount = Math.floor(amount / size);
  }
  return "";
}

/** A count as a person reads it: 12,345. The same in every browser, so that a page reads the same everywhere. */
export function count(n: number): string {
  return n.toLocaleString("en-US");
}

/** A table's rows as the database gave them: "~1,200" for an estimate, "unknown" when it gave none. */
export function rowsLabel(rows: number | null | undefined, exact: boolean): string {
  if (rows === null || rows === undefined) return "unknown";
  return `${exact ? "" : "~"}${count(rows)}`;
}

/** "1 table or view", "3 tables and views". */
export function tablesAndViews(n: number): string {
  return n === 1 ? "1 table or view" : `${count(n)} tables and views`;
}

export type BuildState = "none" | "waiting" | "building" | "ok" | "failed" | "cancelled";

export function buildState(build: Build | null | undefined): BuildState {
  if (!build) return "none";
  if (build.status === "queued") return "waiting";
  if (build.status === "running") return "building";
  if (build.status === "succeeded") return "ok";
  return build.status === "cancelled" ? "cancelled" : "failed";
}

/** Whether a build is still waiting or at work, as far as the API can tell. */
export function buildUnderWay(build: Build | null | undefined): boolean {
  const state = buildState(build);
  return state === "waiting" || state === "building";
}

const BUILD_LABELS: Record<BuildState, string> = {
  none: "Not built",
  waiting: "Waiting for the builder",
  building: "Building",
  ok: "Built",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function buildLabel(build: Build | null | undefined): string {
  return BUILD_LABELS[buildState(build)];
}

// What the steps of a stage are. A stage that is not here has no steps to count.
const STEPS: Record<string, string> = {
  "reading tables": "tables",
  "finding joins": "pairs of columns",
};

/** Where a running build is, in words: "Reading tables: 41 of 97 tables". The stage's name is the engine's own. */
export function progressLabel(build: Build): string {
  if (buildState(build) === "waiting") return "Waiting for the builder to take it.";
  const stage = build.stage ? build.stage[0]!.toUpperCase() + build.stage.slice(1) : "Starting";
  const steps = STEPS[build.stage];
  return steps && build.total > 0 ? `${stage}: ${count(build.done)} of ${count(build.total)} ${steps}` : stage;
}

/** A size on disk as a person reads it: 84 KB, 10.6 MB. */
export function sizeLabel(bytes: number): string {
  if (bytes < 1024) return `${count(bytes)} bytes`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** What a connection needs next on the way to tasks, read from its own record and nothing else. */
export type NextStep = "test" | "scope" | "build" | "run";

export function nextStep(connection: Pick<Connection, "latest_test" | "scope_tables" | "graph">): NextStep {
  if (testState(connection.latest_test) !== "ok") return "test";
  if (connection.scope_tables === 0) return "scope";
  if (!connection.graph) return "build";
  return "run";
}
