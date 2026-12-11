// How a task stands in review, as a badge. "Rejected in review" is said in full.

import { standingLabel, standingLook } from "@/lib/tasks";

export function TaskStanding({ standing }: { standing: string }) {
  return <span className={`state state-${standingLook(standing)}`}>{standingLabel(standing)}</span>;
}
