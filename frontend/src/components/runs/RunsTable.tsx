// Runs as rows: how each stands, how its tasks ended, and when it was asked for.

import Link from "next/link";
import type { Run } from "@/api/client";
import { ago } from "@/lib/connections";
import { countsLine, runLabel, runLook } from "@/lib/runs";

export function RunState({ run }: { run: Pick<Run, "status"> }) {
  return <span className={`state state-${runLook(run)}`}>{runLabel(run)}</span>;
}

type Props = { workspaceId: string; runs: Run[]; caption?: string; withConnection?: boolean };

export function RunsTable({ workspaceId, runs, caption, withConnection = false }: Props) {
  return (
    <table className="table">
      {caption ? <caption>{caption}</caption> : null}
      <thead>
        <tr>
          <th scope="col">Run</th>
          {withConnection ? <th scope="col">Connection</th> : null}
          <th scope="col">State</th>
          <th scope="col">Tasks</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((run) => (
          <tr key={run.id}>
            <th scope="row">
              <Link className="link" href={`/w/${workspaceId}/connections/${run.connection_id}/runs/${run.id}`}>
                Asked for {ago(run.requested_at)}
              </Link>
            </th>
            {withConnection ? <td>{run.connection_name}</td> : null}
            <td>
              <RunState run={run} />
            </td>
            <td>
              {countsLine(run)}
              {run.stopped ? <span className="muted small cell-sub">{run.stopped}</span> : null}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
