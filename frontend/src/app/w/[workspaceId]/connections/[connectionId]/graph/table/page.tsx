"use client";

// One table of the graph: each column as the build found it, the joins that
// touch the table, the codes it says the meaning of, and what people noted
// about it. An editor decides about a column, a join and a code's description
// here, and writes the notes.

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { api, type GraphColumn, type GraphDescribes, type GraphTable } from "@/api/client";
import { BuildNote, GraphPage, GraphTabs, Trail, useDeciding, useGraphBase } from "@/components/graph/GraphPage";
import { JoinsTable } from "@/components/graph/JoinsTable";
import { count } from "@/lib/connections";
import { columnDecision, columnValues, graphPath, nullShare } from "@/lib/graph";

type ColumnChoice = "excluded" | "included" | "marked" | null;

function ColumnDeciding({
  column,
  busy,
  onDecide,
}: {
  column: GraphColumn;
  busy: boolean;
  onDecide: (decision: ColumnChoice) => void;
}) {
  if (column.decision) {
    return (
      <button
        type="button"
        className="secondary small"
        disabled={busy}
        aria-label={`Withdraw the decision about ${column.name}`}
        onClick={() => onDecide(null)}
      >
        Withdraw
      </button>
    );
  }
  // What the rules found, which a person may overrule either way.
  const marked = column.personal_data !== "" && !column.personal_data.startsWith("person:");
  return (
    <span className="actions tight">
      <button
        type="button"
        className="secondary small destructive"
        disabled={busy}
        aria-label={`Exclude ${column.name}`}
        onClick={() => onDecide("excluded")}
      >
        Exclude
      </button>
      {marked ? (
        <button
          type="button"
          className="secondary small"
          disabled={busy}
          aria-label={`Say ${column.name} is not personal data`}
          onClick={() => onDecide("included")}
        >
          Not personal data
        </button>
      ) : (
        <button
          type="button"
          className="secondary small"
          disabled={busy}
          aria-label={`Mark ${column.name} as personal data`}
          onClick={() => onDecide("marked")}
        >
          Personal data
        </button>
      )}
    </span>
  );
}

/** What the build found a code column's codes to mean, and whether a person rejected that (docs/product/R17.md). */
function describedState(pair: GraphDescribes): string {
  if (pair.decision === "rejected") {
    return pair.waiting ? "Rejected by a person; no longer used from the next build" : "Rejected by a person; not used";
  }
  if (pair.waiting) return "Rejection withdrawn; used again from the next build";
  return pair.status === "rejected" ? "Rejected by a person; not used" : "Used to say what a code means";
}

function CodesAndMeanings({
  pairs,
  canChange,
  busy,
  onDecide,
}: {
  pairs: GraphDescribes[];
  canChange: boolean;
  busy: boolean;
  onDecide: (pair: GraphDescribes, decision: "rejected" | null) => void;
}) {
  if (pairs.length === 0) return null;
  return (
    <>
      <h2>Codes and what they mean</h2>
      <p>
        The build found that a column of this table says what another&apos;s codes mean. A task may filter on a code
        and ask about its meaning. Reject a pair whose description does not say what the codes mean.
      </p>
      {pairs.map((pair) => (
        <section key={`${pair.code} ${pair.description}`} className="block" aria-label={`${pair.code} described by ${pair.description}`}>
          <h3>
            {pair.code} → {pair.description}
          </h3>
          <p className="muted small">
            {count(pair.codes)} {pair.codes === 1 ? "code" : "codes"}. {describedState(pair)}.
          </p>
          {pair.meanings_hidden ? (
            <p className="muted small">
              A column of this pair has been excluded or marked as personal data, so its meanings are not shown.
            </p>
          ) : (
            <table className="table">
              <caption>
                {pair.meanings.length < pair.codes ? `The first ${count(pair.meanings.length)} codes` : "Every code"}
              </caption>
              <thead>
                <tr>
                  <th scope="col">{pair.code}</th>
                  <th scope="col">{pair.description}</th>
                </tr>
              </thead>
              <tbody>
                {pair.meanings.map((m) => (
                  <tr key={m.code}>
                    <td>{m.code}</td>
                    <td>{m.meaning}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {canChange ? (
            <div className="actions">
              {pair.decision ? (
                <button
                  type="button"
                  className="secondary small"
                  disabled={busy}
                  aria-label={`Withdraw the rejection of ${pair.description} for ${pair.code}`}
                  onClick={() => onDecide(pair, null)}
                >
                  Withdraw
                </button>
              ) : (
                <button
                  type="button"
                  className="secondary small destructive"
                  disabled={busy}
                  aria-label={`Reject ${pair.description} as what ${pair.code} means`}
                  onClick={() => onDecide(pair, "rejected")}
                >
                  Reject
                </button>
              )}
            </div>
          ) : null}
        </section>
      ))}
    </>
  );
}

function Table({ loaded, reload }: { loaded: GraphTable; reload: () => void }) {
  const { workspaceId, connectionId, connection, base, canChange } = useGraphBase();
  const { busy, problem, decide } = useDeciding(reload);
  const { build, table } = loaded;
  // What the note being written is about: "" for the table, or a column's name.
  const [about, setAbout] = useState("");
  const noted = (column: string) => table.notes.find((n) => n.column === column)?.text ?? "";
  const [text, setText] = useState(() => noted(""));

  return (
    <main className="content wide">
      <Trail
        steps={[
          { label: "Connection", href: connection },
          { label: "Graph", href: base },
        ]}
      />
      <h1>{table.name}</h1>
      <GraphTabs current="tables" />
      <p className="lead">
        {table.is_view ? "A view" : "A table"} of {count(table.columns.length)}{" "}
        {table.columns.length === 1 ? "column" : "columns"}
        {table.rows === null || table.rows === undefined ? "" : ` and ${count(table.rows)} rows`}.
      </p>
      <BuildNote build={build} />
      {problem ? (
        <p role="alert" className="problem spaced">
          {problem}
        </p>
      ) : null}

      {table.notes.map((note) => (
        <p key={note.column} className="pending block">
          <span>
            {note.column ? <strong>{note.column}: </strong> : null}
            {note.text}
          </span>
          <span className="muted small">
            {note.author ? `Noted by ${note.author}. ` : ""}
            {note.waiting ? "The designer sees it from the next build." : ""}
          </span>
        </p>
      ))}

      <table className="table">
        <caption>Columns</caption>
        <thead>
          <tr>
            <th scope="col">Column</th>
            <th scope="col">Role</th>
            <th scope="col" className="number">
              Distinct
            </th>
            <th scope="col" className="number">
              Empty
            </th>
            <th scope="col">Values in the graph</th>
            {canChange ? <th scope="col">Decide</th> : null}
          </tr>
        </thead>
        <tbody>
          {table.columns.map((c) => {
            const decided = columnDecision(c);
            return (
              <tr key={c.name}>
                <th scope="row">
                  {c.name}
                  <span className="muted small cell-sub">
                    {c.native_type}
                    {c.in_primary_key ? ", primary key" : ""}
                  </span>
                </th>
                <td>
                  {c.role || "unknown"}
                  {c.role_reason ? <span className="muted small cell-sub">{c.role_reason}</span> : null}
                </td>
                <td className="number">
                  {c.distinct === null || c.distinct === undefined ? "unknown" : count(c.distinct)}
                  {c.sampled ? <span className="muted small cell-sub">of a sample</span> : null}
                </td>
                <td className="number">{nullShare(c)}</td>
                <td>
                  {c.indexed && c.values > 0 ? (
                    <Link className="link" href={graphPath(base, "values", { table: table.name, column: c.name })}>
                      {columnValues(c)}
                    </Link>
                  ) : (
                    columnValues(c)
                  )}
                  {c.included ? (
                    <span className="muted small cell-sub">
                      A person said it is not personal data; the rules would have marked it ({c.included})
                    </span>
                  ) : null}
                  {/* Once a decision is in the graph, the line above already says it. */}
                  {decided && c.waiting ? <span className="muted small cell-sub">{decided}</span> : null}
                </td>
                {canChange ? (
                  <td>
                    <ColumnDeciding
                      column={c}
                      busy={busy}
                      onDecide={(decision) =>
                        decide(() => api.decideColumn(workspaceId, connectionId, table.name, c.name, decision))
                      }
                    />
                  </td>
                ) : null}
              </tr>
            );
          })}
        </tbody>
      </table>

      <h2>Joins</h2>
      <JoinsTable
        joins={table.joins}
        base={base}
        busy={busy}
        onDecide={
          canChange ? (join, decision) => decide(() => api.decideJoin(workspaceId, connectionId, join, decision)) : undefined
        }
      />

      <CodesAndMeanings
        pairs={table.describes}
        canChange={canChange}
        busy={busy}
        onDecide={(pair, decision) =>
          decide(() =>
            api.decideDescription(
              workspaceId,
              connectionId,
              { table: table.name, code: pair.code, description: pair.description },
              decision,
            ),
          )
        }
      />

      {canChange ? (
        <form
          className="form"
          aria-labelledby="write-note"
          onSubmit={(event) => {
            event.preventDefault();
            decide(() => api.writeNote(workspaceId, connectionId, table.name, about, text));
          }}
        >
          <h2 id="write-note">Write a note</h2>
          <p>
            What someone who knows this database would tell a newcomer. The model that words tasks is given the
            notes on a task&apos;s tables. Leave it empty to remove a note.
          </p>
          <label className="field">
            <span className="field-label">About</span>
            <select
              value={about}
              onChange={(event) => {
                setAbout(event.target.value);
                setText(noted(event.target.value));
              }}
            >
              <option value="">The table</option>
              {table.columns.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span className="field-label">Note</span>
            <textarea rows={3} maxLength={2000} value={text} onChange={(event) => setText(event.target.value)} />
          </label>
          <div className="actions">
            <button type="submit" className="primary" disabled={busy}>
              Save note
            </button>
          </div>
        </form>
      ) : null}
    </main>
  );
}

function TablePage() {
  const { workspaceId, connectionId } = useGraphBase();
  const name = useSearchParams().get("name") ?? "";
  return (
    <GraphPage
      ask={`table ${connectionId} ${name}`}
      load={() => api.graphTable(workspaceId, connectionId, name)}
      what={name ? `The table ${name}` : "That table"}
    >
      {/* Keyed by the table, so that the note being written starts from that table's own. */}
      {(loaded, reload) => <Table key={loaded.table.name} loaded={loaded} reload={reload} />}
    </GraphPage>
  );
}

export default function Page() {
  // The table's name is in the query string, which is read only in the browser.
  return (
    <Suspense>
      <TablePage />
    </Suspense>
  );
}
