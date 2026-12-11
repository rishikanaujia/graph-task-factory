// What a finished build put in the graph, in the words the command line uses.
// Every figure is one the engine counted; a section with nothing to say is
// left out, and a limit that was reached is said first.

import type { BuildReport } from "@/api/client";
import { count, sizeLabel } from "@/lib/connections";

function Counts({ title, of, empty }: { title: string; of: Record<string, number>; empty?: string }) {
  const rows = Object.entries(of).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  if (rows.length === 0) return empty ? <p className="muted">{empty}</p> : null;
  return (
    <table className="table compact">
      <caption>{title}</caption>
      <tbody>
        {rows.map(([name, n]) => (
          <tr key={name}>
            <th scope="row">{name}</th>
            <td className="number">{count(n)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function BuildReportView({ report }: { report: BuildReport }) {
  return (
    <div className="report">
      {report.caps_reached.length > 0 ? (
        <div className="warning" role="note">
          <strong>The build stopped short of everything it could have read.</strong> It reached:
          <ul>
            {report.caps_reached.map((cap) => (
              <li key={cap}>{cap}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <dl className="facts">
        <div>
          <dt>Tables and views</dt>
          <dd>{count(report.tables)}</dd>
        </div>
        <div>
          <dt>Columns</dt>
          <dd>{count(report.columns)}</dd>
        </div>
        <div>
          <dt>Values indexed</dt>
          <dd>
            {count(report.values)} from {count(report.indexed_columns)} columns
          </dd>
        </div>
        <div>
          <dt>Joins the database declares</dt>
          <dd>{count(report.declared_joins)}</dd>
        </div>
        <div>
          <dt>Joins found</dt>
          <dd>
            {count(report.joins_inferred)}, of which {count(report.joins_trusted)} strong enough to make tasks
            from
          </dd>
        </div>
        <div>
          <dt>Marked as personal data</dt>
          <dd>
            {count(report.personal_by_name)} by name, {count(report.personal_by_values)} by values
            {report.personal_by_person > 0 ? `, ${count(report.personal_by_person)} by a person` : ""}. Their values
            are not in the graph.
          </dd>
        </div>
        <div>
          <dt>Took</dt>
          <dd>
            {report.seconds.toFixed(1)} s and {count(report.queries)} queries to the database
          </dd>
        </div>
        <div>
          <dt>Size on disk</dt>
          <dd>{sizeLabel(report.disk_bytes)}</dd>
        </div>
      </dl>
      <div className="report-tables">
        <Counts title="Columns by role" of={report.roles} />
        <Counts title="Columns not indexed, and why" of={report.not_indexed} />
        <Counts title="Joins found, by evidence" of={report.joins_by_evidence} />
      </div>
      {report.columns_truncated > 0 ? (
        <p>
          {count(report.columns_truncated)} indexed{" "}
          {report.columns_truncated === 1 ? "column has" : "columns have"} more distinct values than the limit for
          one column; the most frequent were kept.
        </p>
      ) : null}
      {report.tables_sampled.length > 0 ? <p>Read from a sample, not in full: {report.tables_sampled.join(", ")}.</p> : null}
      {report.tables_without_checksum > 0 ? (
        <p>
          {count(report.tables_without_checksum)}{" "}
          {report.tables_without_checksum === 1
            ? "table or view has no checksum and is tracked by row count."
            : "tables and views have no checksum and are tracked by row count."}
        </p>
      ) : null}
    </div>
  );
}
