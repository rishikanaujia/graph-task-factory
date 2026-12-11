"use client";

// What every page of a connection's graph shares: who may be here is the
// API's to say; this reads one thing from the graph, and says plainly when
// there is no graph yet, when it cannot be read just now, and when what was
// asked for is not in it.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError, type GraphBuild } from "@/api/client";
import { useSession } from "@/components/session";
import { Notice } from "@/components/Notice";
import { ago, tablesAndViews } from "@/lib/connections";
import { graphPath, waitingSentence } from "@/lib/graph";
import { usePolled } from "@/lib/usePolled";

export function useGraphBase(): {
  workspaceId: string;
  connectionId: string;
  connection: string;
  base: string;
  /** Whether the person may decide about the graph: editors and owners. The API decides; this hides what would be refused. */
  canChange: boolean;
} {
  const { workspaceId, connectionId } = useParams<{ workspaceId: string; connectionId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const connection = `/w/${workspaceId}/connections/${connectionId}`;
  return {
    workspaceId,
    connectionId,
    connection,
    base: `${connection}/graph`,
    canChange: role === "owner" || role === "editor",
  };
}

/**
 * Carry out a decision and say what went wrong when it is refused. `then` runs
 * after it, whether or not it was refused, so the page shows what now stands.
 */
export function useDeciding(then: () => void): {
  busy: boolean;
  problem: string;
  decide: (what: () => Promise<unknown>) => void;
} {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  function decide(what: () => Promise<unknown>) {
    setBusy(true);
    setProblem("");
    what()
      .catch((error: unknown) => {
        setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      })
      .finally(() => {
        setBusy(false);
        then();
      });
  }
  return { busy, problem, decide };
}

/** Which build the page was read from, and a word when the scope has moved on since. */
export function BuildNote({ build }: { build: GraphBuild }) {
  return (
    <>
      <p className="muted small">
        Read from the graph built {build.built_at ? ago(build.built_at) : "at an unknown time"} from{" "}
        {tablesAndViews(build.scope_tables)}. Snapshot {build.snapshot ?? "unknown"}.
      </p>
      {build.is_of_scope ? null : (
        <p className="warning spaced" role="note">
          The scope has changed since this graph was built. What is shown is the graph as built.
        </p>
      )}
      {build.decisions_waiting > 0 ? (
        <p className="warning spaced" role="note">
          {waitingSentence(build.decisions_waiting)}. Decisions are shown here at once and take effect when the graph
          is built again, from the connection&apos;s page.
        </p>
      ) : null}
    </>
  );
}

/**
 * The connection's name, for the trail. Until it is read, or if it cannot be, the trail says
 * "Connection": a name is never guessed.
 */
function useConnectionName(workspaceId: string, connectionId: string | undefined): string | null {
  const [name, setName] = useState<string | null>(null);
  useEffect(() => {
    if (!connectionId) return;
    let current = true;
    api.connection(workspaceId, connectionId).then(
      (found) => current && setName(found.name),
      () => current && setName(null),
    );
    return () => {
      current = false;
    };
  }, [workspaceId, connectionId]);
  return name;
}

/** The way back: the connection, named, and the graph. A step whose label is "Connection" is given its name. */
export function Trail({ steps }: { steps: { label: string; href: string }[] }) {
  const { workspaceId, connectionId, connection } = useGraphBase();
  const name = useConnectionName(workspaceId, steps.some((s) => s.href === connection) ? connectionId : undefined);
  return (
    <p className="small trail">
      {steps.map((step, i) => (
        <span key={step.href}>
          {i > 0 ? " / " : ""}
          <Link className="link" href={step.href}>
            {step.href === connection && step.label === "Connection" && name ? name : step.label}
          </Link>
        </span>
      ))}
    </p>
  );
}

export type GraphTab = "tables" | "joins" | "picture" | "search";

/** A graph's own pages, as tabs under its title: the same four on each of them. */
export function GraphTabs({ current }: { current: GraphTab }) {
  const { base } = useGraphBase();
  const tabs: { id: GraphTab; label: string; href: string }[] = [
    { id: "tables", label: "Tables", href: base },
    { id: "joins", label: "Joins", href: graphPath(base, "joins") },
    { id: "picture", label: "Picture", href: graphPath(base, "picture") },
    { id: "search", label: "Find a value", href: graphPath(base, "search") },
  ];
  return (
    <nav className="subnav" aria-label="The graph">
      {tabs.map((tab) => (
        <Link
          key={tab.id}
          href={tab.href}
          className={`subnav-link${tab.id === current ? " current" : ""}`}
          aria-current={tab.id === current ? "page" : undefined}
        >
          {tab.label}
        </Link>
      ))}
    </nav>
  );
}

/**
 * Read one thing from the graph and render it. `what` names what was asked
 * for, for the sentence that says it is not in the graph.
 */
export function GraphPage<T>({
  ask,
  load,
  what,
  children,
}: {
  ask: string;
  load: () => Promise<T>;
  what: string;
  /** `reload` reads the same thing again, for after a decision has changed it. */
  children: (value: T, reload: () => void) => React.ReactNode;
}) {
  const { connection, base } = useGraphBase();
  const { state, reload } = usePolled<T>(ask, load, () => false);

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "ready") return <>{children(state.value, reload)}</>;
  if (state.code === "no_graph") {
    return (
      <Notice title="No graph yet">
        No graph has been built for this connection.{" "}
        <Link className="link" href={connection}>
          Go to the connection to build it
        </Link>
      </Notice>
    );
  }
  if (state.code === "not_in_graph") {
    return (
      <Notice title="Not in this graph">
        {what} is not in this graph. It may have been left out of the scope, or the graph may have been built again
        since.{" "}
        <Link className="link" href={base}>
          The graph&apos;s tables
        </Link>
      </Notice>
    );
  }
  if (state.notFound) {
    return (
      <Notice title="Not found">
        There is no such connection.{" "}
        <Link className="link" href={connection.replace(/\/[^/]+$/, "")}>
          All connections
        </Link>
      </Notice>
    );
  }
  return <Notice title="The graph could not be read">{state.message}</Notice>;
}
