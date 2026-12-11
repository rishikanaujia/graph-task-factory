// Evaluations as rows: which version, how each stands, and each solver's figure.

import Link from "next/link";
import type { Evaluation } from "@/api/client";
import { RunState } from "@/components/runs/RunsTable";
import { ago } from "@/lib/connections";
import { figure, judgedLine, solverName } from "@/lib/evaluations";

type Props = { workspaceId: string; evaluations: Evaluation[]; caption?: string; withVersion?: boolean };

export function EvaluationsTable({ workspaceId, evaluations, caption, withVersion = false }: Props) {
  return (
    <table className="table">
      {caption ? <caption>{caption}</caption> : null}
      <thead>
        <tr>
          <th scope="col">Evaluation</th>
          {withVersion ? <th scope="col">Version</th> : null}
          <th scope="col">State</th>
          <th scope="col">Solved, of the tasks judged</th>
        </tr>
      </thead>
      <tbody>
        {evaluations.map((evaluation) => (
          <tr key={evaluation.id}>
            <th scope="row">
              <Link className="link" href={`/w/${workspaceId}/evaluations/${evaluation.id}`}>
                Asked for {ago(evaluation.requested_at)}
              </Link>
              <span className="muted small cell-sub">{judgedLine(evaluation)}</span>
            </th>
            {withVersion ? (
              <td>
                <Link
                  className="link"
                  href={`/w/${workspaceId}/tasks/sets/${evaluation.set_id}/versions/${evaluation.version}`}
                >
                  {evaluation.set_name}, version {evaluation.version}
                </Link>
                <span className="muted small cell-sub">{evaluation.connection_name}</span>
              </td>
            ) : null}
            <td>
              <RunState run={evaluation} />
              {evaluation.stopped ? <span className="muted small cell-sub">{evaluation.stopped}</span> : null}
            </td>
            <td>
              <ul className="plain figures">
                {evaluation.solvers.map((solver) => (
                  <li key={solver.number}>
                    <span className="figure">{figure(solver)}</span> {solverName(solver)}
                  </li>
                ))}
              </ul>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
