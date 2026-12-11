"use client";

// Choosing a connection's scope: which of its tables and views the workspace
// will use. The list is what the connection's latest successful test could
// read, names and counts only; "Read again" is that test.
//
// What is ticked is kept in the page until it is saved. A name that was chosen
// earlier and is no longer in the database is shown, and is left out when the
// scope is saved. When nothing has been chosen yet, every table listed starts
// ticked. "Save and build" is the way to build a graph: it saves the scope and
// then starts a build of it.

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { api, ApiError, type Catalogue, type Connection, type Scope } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { ago, buildUnderWay, count, rowsLabel, tablesAndViews, testState } from "@/lib/connections";
import { usePolled } from "@/lib/usePolled";

type Loaded = { connection: Connection; catalogue: Catalogue; scope: Scope };

export default function ScopePage() {
  const { workspaceId, connectionId } = useParams<{ workspaceId: string; connectionId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const canChange = role === "owner" || role === "editor";
  const base = `/w/${workspaceId}/connections`;

  const { state, reload } = usePolled<Loaded>(
    `${workspaceId}/${connectionId}`,
    async () => {
      const [connection, catalogue, scope] = await Promise.all([
        api.connection(workspaceId, connectionId),
        api.catalogue(workspaceId, connectionId),
        api.scope(workspaceId, connectionId),
      ]);
      return { connection, catalogue, scope };
    },
    // While a test is under way the list is about to change: ask again until it has ended.
    (loaded) => testState(loaded.connection.latest_test) === "testing",
  );

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? (
      <Notice title="Not found">
        There is no such connection.{" "}
        <Link className="link" href={base}>
          All connections
        </Link>
      </Notice>
    ) : (
      <Notice title="The connection could not be read">{state.message}</Notice>
    );
  }
  return (
    <Chooser
      // What is ticked starts once, from the saved scope or, with none, from every table listed, and is
      // not reset when the list is read again. It starts again only when the list is first read.
      key={`${state.value.connection.id}/${state.value.catalogue.read_at === null ? "unread" : "read"}`}
      workspaceId={workspaceId}
      loaded={state.value}
      canChange={canChange}
      back={`${base}/${state.value.connection.id}`}
      reload={reload}
    />
  );
}

function Chooser({
  workspaceId,
  loaded,
  canChange,
  back,
  reload,
}: {
  workspaceId: string;
  loaded: Loaded;
  canChange: boolean;
  back: string;
  reload: () => void;
}) {
  const { connection, catalogue } = loaded;
  const router = useRouter();
  const [chosen, setChosen] = useState<ReadonlySet<string>>(
    () => new Set(loaded.scope.tables.length > 0 ? loaded.scope.tables : catalogue.tables.map((t) => t.name)),
  );
  const [filter, setFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  const offered = useMemo(() => new Set(catalogue.tables.map((t) => t.name)), [catalogue.tables]);
  const gone = [...chosen].filter((name) => !offered.has(name)).sort();
  const kept = [...chosen].filter((name) => offered.has(name)).sort();
  const wanted = filter.trim().toLowerCase();
  const shown = wanted ? catalogue.tables.filter((t) => t.name.toLowerCase().includes(wanted)) : catalogue.tables;
  const reading = testState(connection.latest_test) === "testing";
  const building = buildUnderWay(connection.latest_build);

  function tick(names: string[], on: boolean) {
    setChosen((was) => {
      const next = new Set(was);
      for (const name of names) {
        if (on) next.add(name);
        else next.delete(name);
      }
      return next;
    });
  }

  async function act(what: () => Promise<unknown>, then: () => void) {
    setBusy(true);
    setProblem("");
    try {
      await what();
      then();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      reload();
    } finally {
      setBusy(false);
    }
  }

  const readAgain = canChange ? (
    <button
      type="button"
      className="secondary"
      disabled={busy || reading}
      onClick={() => void act(() => api.testConnection(workspaceId, connection.id), reload)}
    >
      {reading ? "Reading" : catalogue.read_at ? "Read again" : "Test the connection"}
    </button>
  ) : null;

  return (
    <main className="content">
      <p className="small">
        <Link className="link" href={back}>
          {connection.name}
        </Link>
      </p>
      <h1>Scope of {connection.name}</h1>
      <p className="lead">
        The tables and views this workspace uses from the connection. A graph is built from them, and tasks are
        made only from them.
      </p>

      {problem ? (
        <p role="alert" className="problem spaced">
          {problem}
        </p>
      ) : null}

      {catalogue.read_at === null ? (
        <div className="pending block">
          <p>
            {reading
              ? "The connection is being tested. Its tables and views will be listed here when the test has passed."
              : "This connection's tables have not been read yet. They are listed once a test of it has passed."}
          </p>
          {readAgain}
        </div>
      ) : (
        <>
          <div className="toolbar">
            <label className="field toolbar-filter">
              <span className="field-label">Show names containing</span>
              <input
                type="search"
                autoCapitalize="none"
                spellCheck={false}
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
              />
            </label>
            {canChange ? (
              <>
                <button
                  type="button"
                  className="secondary"
                  onClick={() =>
                    tick(
                      shown.map((t) => t.name),
                      true,
                    )
                  }
                >
                  Choose all shown
                </button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() =>
                    tick(
                      shown.map((t) => t.name),
                      false,
                    )
                  }
                >
                  Clear all shown
                </button>
              </>
            ) : null}
          </div>
          <p className="muted small spaced" aria-live="polite">
            {count(kept.length)} of {tablesAndViews(catalogue.tables.length)} chosen
            {wanted ? `; ${count(shown.length)} shown` : ""}. Read {ago(catalogue.read_at)}.
          </p>
          {canChange && loaded.scope.tables.length === 0 ? (
            <p className="muted small spaced">Nothing was chosen yet, so every table and view starts ticked.</p>
          ) : null}
          {canChange && building ? (
            <p className="warning spaced" role="note">
              A build of this connection is under way. It can be built again once it has finished.
            </p>
          ) : null}
          {catalogue.truncated ? (
            <p className="warning spaced" role="note">
              The database has more tables and views than are listed here. The first {count(catalogue.tables.length)}{" "}
              by name are shown.
            </p>
          ) : null}
          {gone.length > 0 ? (
            <p className="warning spaced" role="note">
              {gone.length === 1 ? "One chosen table is" : `${count(gone.length)} chosen tables are`} no longer in the
              database: {gone.join(", ")}. {canChange ? "They are left out when the scope is saved." : ""}
            </p>
          ) : null}

          {shown.length === 0 ? (
            <p className="pending">
              {catalogue.tables.length === 0
                ? "The account can read no table or view."
                : "No table or view has a name containing that."}
            </p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Table or view</th>
                  <th scope="col">Kind</th>
                  <th scope="col" className="number">
                    Columns
                  </th>
                  <th scope="col" className="number">
                    Rows
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((t) => (
                  <tr key={t.name}>
                    <th scope="row">
                      <label className="pick">
                        <input
                          type="checkbox"
                          checked={chosen.has(t.name)}
                          disabled={!canChange}
                          onChange={(event) => tick([t.name], event.target.checked)}
                        />
                        <span>{t.name}</span>
                      </label>
                    </th>
                    <td>{t.is_view ? "View" : "Table"}</td>
                    <td className="number">{count(t.columns)}</td>
                    <td className="number">{rowsLabel(t.rows, t.rows_exact)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className="muted small spaced">
            A row count with ~ is the database&apos;s own estimate. An estimate of 0 does not mean the table is empty.
          </p>

          {/* A long list of tables: its buttons stay at the bottom of the window, with how many are chosen. */}
          <div className="actions spaced sticky-bar">
            {canChange ? (
              <span className="muted small sticky-bar-note">{count(kept.length)} chosen</span>
            ) : null}
            {canChange ? (
              <button
                type="button"
                className="primary"
                disabled={busy || kept.length === 0 || building}
                onClick={() =>
                  void act(
                    async () => {
                      await api.setScope(workspaceId, connection.id, kept);
                      await api.startBuild(workspaceId, connection.id);
                    },
                    () => router.push(back),
                  )
                }
              >
                {busy ? "Saving" : "Save and build"}
              </button>
            ) : null}
            {canChange ? (
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={() =>
                  void act(
                    () => api.setScope(workspaceId, connection.id, kept),
                    () => router.push(back),
                  )
                }
              >
                Save scope
              </button>
            ) : null}
            <Link href={back} className="secondary">
              {canChange ? "Cancel" : "Back"}
            </Link>
            {readAgain}
          </div>
        </>
      )}
    </main>
  );
}
