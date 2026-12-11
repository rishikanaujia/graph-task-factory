// How a task's data stands, as a badge: still answers, stale, or not checked.

import { dataLabel, dataLook } from "@/lib/dataChecks";

export function DataStanding({ standing }: { standing: string }) {
  return <span className={`state state-${dataLook(standing)}`}>{dataLabel(standing)}</span>;
}
