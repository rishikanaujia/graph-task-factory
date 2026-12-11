"use client";

// What the workspace's model work came to: this month against the limit, by kind
// of work and by model, earlier months, and the prices it is counted at. An owner
// sets the monthly limit. Prices are the installation's and are only shown.

import { useParams } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type Cost, type Spent } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { SettingsNav } from "@/components/settings/SettingsNav";
import { count } from "@/lib/connections";
import { costSays, kindLabel, leftOut, monthLabel, monthSays, NOT_A_BILL } from "@/lib/cost";
import { usePolled } from "@/lib/usePolled";

function Figures({ spent, currency }: { spent: Spent; currency: string }) {
  return (
    <>
      <td className="number">{count(spent.requests)}</td>
      <td className="number">{count(spent.sent)}</td>
      <td className="number">{count(spent.received)}</td>
      <td className="number">{costSays(spent, currency)}</td>
    </>
  );
}

function Head({ first }: { first: string }) {
  return (
    <thead>
      <tr>
        <th scope="col">{first}</th>
        <th scope="col" className="number">
          Requests
        </th>
        <th scope="col" className="number">
          Tokens sent
        </th>
        <th scope="col" className="number">
          Tokens received
        </th>
        <th scope="col" className="number">
          Cost
        </th>
      </tr>
    </thead>
  );
}

function Limit({ cost, workspaceId, onSaved }: { cost: Cost; workspaceId: string; onSaved: (now: Cost) => void }) {
  const [typed, setTyped] = useState(cost.limit ?? "");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [done, setDone] = useState("");

  async function save(limit: string | null) {
    setBusy(true);
    setProblem("");
    setDone("");
    try {
      const now = await api.setCostLimit(workspaceId, limit);
      onSaved(now);
      setTyped(now.limit ?? "");
      setDone(now.limit === null ? "The limit is removed. Cost is still counted." : `The limit is ${now.limit} ${now.currency} a month.`);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const wanted = typed.trim();
    if (!wanted) {
      setProblem("Type an amount, such as 25 or 25.50. To have no limit, remove it.");
      return;
    }
    void save(wanted);
  }

  return (
    <form className="form" onSubmit={submit} noValidate>
      <label className="field field-short">
        <span className="field-label">Monthly limit, in {cost.currency}</span>
        <input inputMode="decimal" value={typed} onChange={(event) => setTyped(event.target.value)} />
      </label>
      <p className="field-hint">
        For a calendar month, which begins at midnight UTC on the first. It is checked between tasks, so it can be
        passed by what one task costs.
      </p>
      {problem ? (
        <p role="alert" className="problem">
          {problem}
        </p>
      ) : null}
      {done ? (
        <p role="status" className="pending">
          {done}
        </p>
      ) : null}
      <div className="actions">
        <button type="submit" className="primary" disabled={busy}>
          Set limit
        </button>
        {cost.limit !== null && cost.ceiling === null ? (
          <button type="button" className="secondary destructive" disabled={busy} onClick={() => void save(null)}>
            Remove limit
          </button>
        ) : null}
      </div>
    </form>
  );
}

export default function CostPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const isOwner = role === "owner";
  const { state } = usePolled(workspaceId, () => api.cost(workspaceId), () => false);
  // What the server answered when the limit was last set here, which is newer than what the page was opened with.
  const [saved, setSaved] = useState<Cost | null>(null);

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return <Notice title={state.notFound ? "Not found" : "The cost could not be read"}>{state.message}</Notice>;
  }
  const cost = saved ?? state.value;
  const missing = leftOut(cost.spent);
  const unpriced = cost.no_price.map((m) => `${m.model} (${m.provider})`).join(", ");

  return (
    <main className="content">
      <h1>Settings</h1>
      <SettingsNav workspaceId={workspaceId} current="cost" isOwner={isOwner} />
      <h2>Cost</h2>
      <p className="lead">What this workspace&apos;s runs, evaluations and edits asked of models, and what that came to.</p>
      <p className="muted small">{NOT_A_BILL}</p>

      <div className="result" aria-label="This month">
        <p className="result-head">
          <strong>{monthLabel(cost.month)}</strong>
          {cost.limit_reached ? <span className="state state-failed">Limit reached</span> : null}
        </p>
        <p>{monthSays(cost)}</p>
        {cost.limit !== null && !cost.limit_reached ? (
          <progress max={Number(cost.limit) || 1} value={Number(cost.spent.cost)} aria-label="Spent of the limit" />
        ) : null}
        {missing.map((sentence) => (
          <p className="muted small" key={sentence}>
            {sentence}
          </p>
        ))}
      </div>

      {cost.limit_reached ? (
        <p className="warning spaced" role="note">
          <strong>New work that asks a model is refused,</strong> and a run or an evaluation under way stops before its
          next task, keeping what it decided. It can be carried on from its page once the limit is raised, or when the
          next month begins.
        </p>
      ) : null}
      {cost.no_price.length > 0 ? (
        <p className="warning spaced" role="note">
          <strong>No price is set for {unpriced}.</strong> What it costs is not known, and is shown as not known,
          never as nothing.{" "}
          {cost.limit !== null
            ? "With a limit set, work that would use it is refused: its cost could not be counted against the limit."
            : "If a limit is set, work that would use it will be refused."}{" "}
          Whoever runs this installation sets prices, with <code>gtf-admin set-price</code>.
        </p>
      ) : null}

      <h3>The monthly limit</h3>
      {cost.ceiling !== null ? (
        <p className="muted">
          It can be at most {cost.ceiling} {cost.currency} a month, and cannot be removed. Whoever runs this
          installation can raise that.
        </p>
      ) : null}
      {isOwner ? (
        <Limit cost={cost} workspaceId={workspaceId} onSaved={setSaved} />
      ) : (
        <p className="muted">
          {cost.limit === null ? "None is set." : `${cost.limit} ${cost.currency} a month.`} Only an owner of this
          workspace changes it.
        </p>
      )}

      <h3>This month, by kind of work</h3>
      {cost.by_kind.length === 0 ? (
        <p className="muted">No model has been asked this month.</p>
      ) : (
        <table className="table compact">
          <Head first="Work" />
          <tbody>
            {cost.by_kind.map((line) => (
              <tr key={line.kind}>
                <th scope="row">{kindLabel(line.kind)}</th>
                <Figures spent={line} currency={cost.currency} />
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {cost.by_model.length > 0 ? (
        <>
          <h3>This month, by model</h3>
          <table className="table compact">
            <Head first="Model" />
            <tbody>
              {cost.by_model.map((line) => (
                <tr key={`${line.provider} ${line.model}`}>
                  <th scope="row">
                    {line.model} <span className="muted">({line.provider})</span>
                  </th>
                  <Figures spent={line} currency={cost.currency} />
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}

      <h3>Earlier months</h3>
      {cost.earlier.length === 0 ? (
        <p className="muted">None with any work.</p>
      ) : (
        <table className="table compact">
          <Head first="Month" />
          <tbody>
            {cost.earlier.map((line) => (
              <tr key={line.month}>
                <th scope="row">{monthLabel(line.month)}</th>
                <Figures spent={line} currency={cost.currency} />
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h3>Prices</h3>
      {cost.prices.length === 0 ? (
        <p className="muted">No price is set on this installation.</p>
      ) : (
        <table className="table compact">
          <thead>
            <tr>
              <th scope="col">Model</th>
              <th scope="col" className="number">
                A million tokens sent
              </th>
              <th scope="col" className="number">
                A million tokens received
              </th>
              <th scope="col">Since</th>
            </tr>
          </thead>
          <tbody>
            {cost.prices.map((price) => (
              <tr key={`${price.provider} ${price.model}`}>
                <th scope="row">
                  {price.model} <span className="muted">({price.provider})</span>
                </th>
                <td className="number">
                  {price.sent} {cost.currency}
                </td>
                <td className="number">
                  {price.received} {cost.currency}
                </td>
                <td>{new Date(price.since).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" })}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="muted small">
        Prices are set for the whole installation by whoever runs it. A change applies from then on: work already
        counted keeps the price it was counted at.
      </p>
    </main>
  );
}
