"use client";

// The audit log: who did what in this workspace, newest first. For owners.
// It is read here and changed nowhere: the application writes an entry with
// each change, and the database refuses to alter or remove one.
//
// Names and details come from what people and connections were called, so
// all of it is shown as text.

import { useParams } from "next/navigation";
import { useState } from "react";
import { api, type AuditPage } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { SettingsNav } from "@/components/settings/SettingsNav";
import { actionLabel, detailPairs, KIND_VALUES, kindLabel, moment } from "@/lib/audit";
import { count } from "@/lib/connections";
import { usePolled } from "@/lib/usePolled";

// Entries on one page.
const PAGE = 50;

export default function AuditLog() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  // Nothing is asked of the server until the person reading is known to be an owner.
  if (session.status === "loading") return <Notice title="Loading" />;
  if (role !== "owner") {
    return (
      <main className="content">
        <h1>Settings</h1>
        <SettingsNav workspaceId={workspaceId} current="audit" isOwner={false} />
        <p className="pending">Only an owner of this workspace reads its audit log.</p>
      </main>
    );
  }
  return <Log workspaceId={workspaceId} />;
}

function Log({ workspaceId }: { workspaceId: string }) {
  const [kind, setKind] = useState("");
  const [actor, setActor] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [offset, setOffset] = useState(0);
  const { state } = usePolled<AuditPage>(
    `${workspaceId}/${kind}/${actor}/${since}/${until}/${offset}`,
    () => api.auditLog(workspaceId, { kind, actor, since, until, limit: PAGE, offset }),
    () => false,
  );

  if (state.status === "failed" && state.notFound) return <Notice title="Not found">There is no such workspace.</Notice>;

  // Any change of what is asked for starts again from the newest.
  function narrow(change: () => void) {
    change();
    setOffset(0);
  }
  const page = state.status === "ready" ? state.value : null;

  return (
    <main className="content wide">
      <h1>Settings</h1>
      <SettingsNav workspaceId={workspaceId} current="audit" isOwner />
      <h2>Audit log</h2>
      <p className="lead">
        Every change made in this workspace: who, what, and when. It cannot be edited, here or anywhere.
      </p>
      <div className="toolbar">
        <label className="field field-short">
          <span className="field-label">Kind</span>
          <select value={kind} onChange={(event) => narrow(() => setKind(event.target.value))}>
            <option value="">Everything</option>
            {KIND_VALUES.map((k) => (
              <option key={k} value={k}>
                {kindLabel(k)}
              </option>
            ))}
          </select>
        </label>
        <label className="field toolbar-filter">
          <span className="field-label">Who</span>
          <select value={actor} onChange={(event) => narrow(() => setActor(event.target.value))}>
            <option value="">Everyone</option>
            {(page?.actors ?? []).map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </label>
        <label className="field field-short">
          <span className="field-label">From</span>
          <input type="date" value={since} onChange={(event) => narrow(() => setSince(event.target.value))} />
        </label>
        <label className="field field-short">
          <span className="field-label">To</span>
          <input type="date" value={until} onChange={(event) => narrow(() => setUntil(event.target.value))} />
        </label>
      </div>
      <p className="muted small spaced">Days are counted in UTC, and both the first and the last are included.</p>

      {state.status === "loading" ? <p className="pending">Loading</p> : null}
      {state.status === "failed" ? (
        <p role="alert" className="problem spaced">
          {state.message}
        </p>
      ) : null}
      {page && page.entries.length === 0 ? <p className="pending">Nothing was recorded that matches.</p> : null}
      {page && page.entries.length > 0 ? (
        <>
          <table className="table">
            <thead>
              <tr>
                <th scope="col">When</th>
                <th scope="col">Who</th>
                <th scope="col">What</th>
                <th scope="col">On</th>
                <th scope="col">Recorded with it</th>
              </tr>
            </thead>
            <tbody>
              {page.entries.map((entry) => (
                <tr key={entry.id}>
                  <td className="nowrap">{moment(entry.at)}</td>
                  <td>{entry.actor}</td>
                  <td>
                    {actionLabel(entry.action)}
                    {entry.kind ? <span className="muted small cell-sub">{kindLabel(entry.kind)}</span> : null}
                  </td>
                  <td>{entry.target}</td>
                  <td>
                    {detailPairs(entry.details).map((pair) => (
                      <span className="detail" key={pair.name}>
                        <span className="muted">{pair.name}:</span> {pair.value}
                      </span>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="actions spaced">
            {offset > 0 ? (
              <button type="button" className="secondary" onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                Later
              </button>
            ) : null}
            {offset + page.entries.length < page.total ? (
              <button type="button" className="secondary" onClick={() => setOffset(offset + PAGE)}>
                Earlier
              </button>
            ) : null}
            <span className="muted small">
              {count(offset + 1)} to {count(offset + page.entries.length)} of {count(page.total)}
            </span>
          </div>
        </>
      ) : null}
    </main>
  );
}
