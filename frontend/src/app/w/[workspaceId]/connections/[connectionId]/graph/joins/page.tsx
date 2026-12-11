"use client";

// Every join of the graph, declared and found, strongest first, each with the
// evidence for it and whether tasks are made with it. An editor confirms or
// rejects a join here, and adds one the build did not find.

import { useState } from "react";
import { api, type GraphJoins, type GraphTables } from "@/api/client";
import { ColumnPicker, type Picked } from "@/components/graph/ColumnPicker";
import { BuildNote, GraphPage, GraphTabs, Trail, useDeciding, useGraphBase } from "@/components/graph/GraphPage";
import { JoinsTable } from "@/components/graph/JoinsTable";
import { count } from "@/lib/connections";

type Loaded = { joins: GraphJoins; tables: GraphTables };
const NONE: Picked = { table: "", column: "" };

function Joins({ loaded, reload }: { loaded: Loaded; reload: () => void }) {
  const { workspaceId, connectionId, connection, base, canChange } = useGraphBase();
  const { busy, problem, decide } = useDeciding(reload);
  const [from, setFrom] = useState<Picked>(NONE);
  const [to, setTo] = useState<Picked>(NONE);
  const { build, joins } = loaded.joins;
  const used = joins.filter((j) => j.usable).length;
  const names = loaded.tables.tables.map((t) => t.name);
  const ready = from.table && from.column && to.table && to.column;

  return (
    <main className="content wide">
      <Trail
        steps={[
          { label: "Connection", href: connection },
          { label: "Graph", href: base },
        ]}
      />
      <h1>Joins</h1>
      <GraphTabs current="joins" />
      <p className="lead">
        {count(joins.length)} {joins.length === 1 ? "join" : "joins"}, of which {count(used)}{" "}
        {used === 1 ? "is" : "are"} used to make tasks: those the database declares, and those found with strong
        enough evidence. A wrong join makes a task whose SQL runs and means nothing.
      </p>
      <BuildNote build={build} />
      {problem ? (
        <p role="alert" className="problem spaced">
          {problem}
        </p>
      ) : null}
      <JoinsTable
        joins={joins}
        base={base}
        busy={busy}
        onDecide={
          canChange ? (join, decision) => decide(() => api.decideJoin(workspaceId, connectionId, join, decision)) : undefined
        }
      />

      {canChange ? (
        <form
          className="form wide-form"
          aria-labelledby="add-join"
          onSubmit={(event) => {
            event.preventDefault();
            decide(async () => {
              await api.addJoin(workspaceId, connectionId, {
                from_table: from.table,
                from_column: from.column,
                to_table: to.table,
                to_column: to.column,
              });
              setFrom(NONE);
              setTo(NONE);
            });
          }}
        >
          <h2 id="add-join">Add a join</h2>
          <p>
            For two columns that join and that the build did not find. The next build measures how far their values
            match, records the join as yours, and uses it for tasks whatever it measures.
          </p>
          <div className="field-row">
            <ColumnPicker
              label="One column"
              workspaceId={workspaceId}
              connectionId={connectionId}
              tables={names}
              value={from}
              onChange={setFrom}
            />
            <ColumnPicker
              label="The other"
              workspaceId={workspaceId}
              connectionId={connectionId}
              tables={names}
              value={to}
              onChange={setTo}
            />
          </div>
          <div className="actions">
            <button type="submit" className="primary" disabled={busy || !ready}>
              Add join
            </button>
            {ready ? null : <span className="why-not">Choose a table and a column on both sides.</span>}
          </div>
        </form>
      ) : null}
    </main>
  );
}

export default function GraphJoinsPage() {
  const { workspaceId, connectionId } = useGraphBase();
  return (
    <GraphPage<Loaded>
      ask={`joins ${connectionId}`}
      load={async () => {
        const [joins, tables] = await Promise.all([
          api.graphJoins(workspaceId, connectionId),
          api.graphTables(workspaceId, connectionId),
        ]);
        return { joins, tables };
      }}
      what="That"
    >
      {(loaded, reload) => <Joins loaded={loaded} reload={reload} />}
    </GraphPage>
  );
}
