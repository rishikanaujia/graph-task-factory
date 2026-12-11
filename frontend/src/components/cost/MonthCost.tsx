"use client";

// Where the workspace's month stands against its limit, beside a form that starts
// work that asks a model. It says nothing until it has been read, and nothing if
// it cannot be: the form's own refusal is what stops work.

import Link from "next/link";
import { api } from "@/api/client";
import { monthSays } from "@/lib/cost";
import { usePolled } from "@/lib/usePolled";

export function MonthCost({ workspaceId }: { workspaceId: string }) {
  const { state } = usePolled(`${workspaceId}/cost`, () => api.cost(workspaceId), () => false);
  if (state.status !== "ready") return null;
  return (
    <p className="muted small" aria-label="Cost this month">
      {monthSays(state.value)}{" "}
      <Link className="link" href={`/w/${workspaceId}/settings/cost`}>
        Cost
      </Link>
    </p>
  );
}
