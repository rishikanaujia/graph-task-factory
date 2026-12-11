"use client";

// Joins as a table: the two columns, where the join came from, the evidence
// for it in a sentence, whether tasks are made with it, and for an editor the
// decision. Everything from the database is shown as text.

import Link from "next/link";
import type { GraphJoin } from "@/api/client";
import { graphPath, joinEvidence, joinOrigin, joinUse, percent } from "@/lib/graph";

type Decide = (join: GraphJoin, decision: "confirmed" | "rejected" | null) => void;

function Decision({ join, busy, onDecide }: { join: GraphJoin; busy: boolean; onDecide: Decide }) {
  const between = `${join.from_table}.${join.from_column} and ${join.to_table}.${join.to_column}`;
  if (join.decision) {
    return (
      <button
        type="button"
        className="secondary small"
        disabled={busy}
        aria-label={`Withdraw the decision about ${between}`}
        onClick={() => onDecide(join, null)}
      >
        {join.decision === "added" ? "Remove" : "Withdraw"}
      </button>
    );
  }
  return (
    <span className="actions tight">
      {/* A key the database declares is used already; confirming it would say nothing. */}
      {join.origin === "declared" ? null : (
        <button
          type="button"
          className="secondary small"
          disabled={busy}
          aria-label={`Confirm the join between ${between}`}
          onClick={() => onDecide(join, "confirmed")}
        >
          Confirm
        </button>
      )}
      <button
        type="button"
        className="secondary small destructive"
        disabled={busy}
        aria-label={`Reject the join between ${between}`}
        onClick={() => onDecide(join, "rejected")}
      >
        Reject
      </button>
    </span>
  );
}

export function JoinsTable({
  joins,
  base,
  caption,
  onDecide,
  busy = false,
}: {
  joins: GraphJoin[];
  base: string;
  caption?: string;
  /** Given for a person who may decide; without it the table only shows. */
  onDecide?: Decide;
  busy?: boolean;
}) {
  if (joins.length === 0) return <p className="pending">No join here, declared or found.</p>;
  return (
    <table className={`table joins${onDecide ? " deciding" : ""}`}>
      {caption ? <caption>{caption}</caption> : null}
      <thead>
        <tr>
          <th scope="col">From</th>
          <th scope="col">To</th>
          <th scope="col">Where it came from</th>
          <th scope="col">Evidence</th>
          <th scope="col">Use</th>
          {onDecide ? <th scope="col">Decide</th> : null}
        </tr>
      </thead>
      <tbody>
        {joins.map((j) => {
          const rejected = j.status === "rejected";
          const words = joinUse(j);
          return (
            <tr key={`${j.from_table}\u001f${j.from_column}\u001f${j.to_table}\u001f${j.to_column}`}>
              <td>
                <Link className="link" href={graphPath(base, "table", { name: j.from_table })}>
                  {j.from_table}
                </Link>
                <span className="cell-sub">{j.from_column}</span>
              </td>
              <td>
                <Link className="link" href={graphPath(base, "table", { name: j.to_table })}>
                  {j.to_table}
                </Link>
                <span className="cell-sub">{j.to_column}</span>
              </td>
              <td>
                {joinOrigin(j)}
                {j.confidence !== null && j.confidence !== undefined ? (
                  <span className="muted small cell-sub">Confidence {percent(j.confidence)}</span>
                ) : null}
              </td>
              <td>{joinEvidence(j)}</td>
              <td>
                <span className={`state state-${j.usable ? "ok" : rejected ? "failed" : "none"}`}>
                  {j.usable ? "Used" : "Not used"}
                </span>
                {/* Said only when it adds something: why not, or that a person decided. */}
                {words === "Used for tasks" ? null : <span className="muted small cell-sub">{words}</span>}
              </td>
              {onDecide ? (
                <td>
                  <Decision join={j} busy={busy} onDecide={onDecide} />
                </td>
              ) : null}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
