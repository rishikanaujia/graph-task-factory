"use client";

// Which model does each role in this workspace. An owner chooses, for each
// role, among the models the installation's providers offer; a role left to
// the installation uses the installation's own. The workspace may require that
// every role's prompts stay on this installation.
//
// A workspace does not bring an address or a key of its own: those are the
// installation's, and are in no page.

import { useParams } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type ModelSettings } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { SettingsNav } from "@/components/settings/SettingsNav";
import { ago } from "@/lib/connections";
import { ROLE_RECEIVES, roleLabel } from "@/lib/runs";
import { usePolled } from "@/lib/usePolled";

const ROLES = ["designer", "author", "solver", "describer"] as const;
// Seconds the page keeps reading again after "Refresh": the runner lists the models when it is free.
const REFRESH_WAIT_MS = 15_000;

/** A choice as one value for a select: the provider and the model, or empty for the installation's own. */
function key(provider: string, model: string): string {
  return `${provider}\n${model}`;
}

/** What the workspace has chosen, by role. A role using the installation's own is not among them. */
function choicesOf(settings: ModelSettings): Record<string, string> {
  return Object.fromEntries(settings.roles.filter((r) => r.chosen).map((r) => [r.role, key(r.provider, r.model)]));
}

function providerLabel(provider: string): string {
  return provider === "ollama" ? "Local model server" : provider === "litellm" ? "Model gateway" : provider;
}

function Form({ loaded, isOwner, workspaceId, reload }: { loaded: ModelSettings; isOwner: boolean; workspaceId: string; reload: () => void }) {
  const [chosen, setChosen] = useState<Record<string, string>>(() => choicesOf(loaded));
  const [localOnly, setLocalOnly] = useState(loaded.local_only);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [said, setSaid] = useState("");

  const offers = loaded.offers;
  const local = new Set(offers.filter((o) => o.local).map((o) => o.provider));
  const own = new Map(loaded.installation.map((r) => [r.role, r]));

  /** Where a role's prompts would go with what is chosen on the page now. */
  function stays(role: string): boolean | null {
    const picked = chosen[role];
    if (picked) return local.has(picked.split("\n")[0]!);
    return own.get(role)?.local ?? null;
  }

  async function act(what: () => Promise<unknown>, then: string) {
    setBusy(true);
    setProblem("");
    setSaid("");
    try {
      await what();
      setSaid(then);
      reload();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  function save(event: React.FormEvent) {
    event.preventDefault();
    const roles = Object.fromEntries(
      ROLES.map((role) => {
        const [provider, model] = (chosen[role] ?? "").split("\n");
        return [role, provider && model ? { provider, model } : null];
      }),
    );
    void act(async () => {
      const kept = await api.setModelSettings(workspaceId, { roles, local_only: localOnly });
      // Shown as the server kept them.
      setChosen(choicesOf(kept));
      setLocalOnly(kept.local_only);
    }, "Saved. A run started from now on uses these; a run under way keeps the models it was started with.");
  }

  return (
    <>
      <form className="form wide-form" onSubmit={save}>
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Role</th>
              <th scope="col">Model</th>
              <th scope="col">Its prompts</th>
            </tr>
          </thead>
          <tbody>
            {ROLES.map((role) => {
              const installation = own.get(role);
              const where = stays(role);
              return (
                <tr key={role}>
                  <th scope="row">
                    {roleLabel(role)}
                    <span className="muted small cell-sub">{ROLE_RECEIVES[role]}</span>
                  </th>
                  <td>
                    {isOwner ? (
                      <select
                        aria-label={`Model for the ${role}`}
                        value={chosen[role] ?? ""}
                        disabled={busy}
                        onChange={(event) => setChosen((was) => ({ ...was, [role]: event.target.value }))}
                      >
                        <option value="">
                          {installation?.model
                            ? `The installation's: ${installation.model}`
                            : "The installation's (none is set)"}
                        </option>
                        {offers
                          .filter((o) => o.models.length > 0)
                          .map((o) => (
                            <optgroup key={o.provider} label={providerLabel(o.provider)}>
                              {o.models.map((model) => (
                                <option key={model} value={key(o.provider, model)}>
                                  {model}
                                </option>
                              ))}
                            </optgroup>
                          ))}
                        {/* A choice kept from before that is no longer offered is still shown as what is chosen. */}
                        {chosen[role] && !offers.some((o) => o.models.some((m) => key(o.provider, m) === chosen[role])) ? (
                          <option value={chosen[role]}>{chosen[role]!.split("\n")[1]} (no longer offered)</option>
                        ) : null}
                      </select>
                    ) : (
                      (loaded.roles.find((r) => r.role === role)?.model ?? "None set")
                    )}
                  </td>
                  <td>
                    {where === null
                      ? "Not known"
                      : where
                        ? "Stay on this installation"
                        : "Sent to the model gateway"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>

        <label className="check">
          <input
            type="checkbox"
            checked={localOnly}
            disabled={!isOwner || busy}
            onChange={(event) => setLocalOnly(event.target.checked)}
          />
          <span>Keep everything on this installation</span>
        </label>
        <p className="field-hint">
          With this on, a run starts only if the designer, the author and the solver all use a local model. Nothing
          from this workspace&apos;s databases is then sent to the model gateway.
        </p>
        {localOnly && ROLES.slice(0, 3).some((role) => stays(role) === false) ? (
          <p className="warning" role="note">
            As chosen above, {ROLES.slice(0, 3).filter((role) => stays(role) === false).join(", ")} would send
            prompts to the model gateway. Choose a local model for each, or this cannot be saved.
          </p>
        ) : null}

        {problem ? (
          <p role="alert" className="problem">
            {problem}
          </p>
        ) : null}
        {said ? (
          <p role="status" className="pending">
            {said}
          </p>
        ) : null}
        {isOwner ? (
          <div className="actions">
            <button type="submit" className="primary" disabled={busy}>
              Save models
            </button>
          </div>
        ) : (
          <p className="muted small">Only an owner of this workspace changes these.</p>
        )}
      </form>

      <div className="heading">
        <h2>What is offered</h2>
        {isOwner ? (
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={() =>
              void act(
                () => api.refreshModels(workspaceId),
                "Asked. The runner lists the models when it is free; a run under way is not interrupted for it.",
              )
            }
          >
            Refresh
          </button>
        ) : null}
      </div>
      {offers.length === 0 ? (
        <p className="pending">
          No service that generates tasks has started on this installation, so what it offers is not known.
        </p>
      ) : (
        <table className="table offered">
          <thead>
            <tr>
              <th scope="col">Provider</th>
              <th scope="col">Its prompts</th>
              <th scope="col">Models</th>
            </tr>
          </thead>
          <tbody>
            {offers.map((offer) => (
              <tr key={offer.provider}>
                <th scope="row">
                  {providerLabel(offer.provider)}
                  <span className="muted small cell-sub">listed {ago(offer.reported_at)}</span>
                </th>
                <td>{offer.local ? "Stay on this installation" : "Leave this installation"}</td>
                <td>
                  {offer.problem ? (
                    <span className="muted">{offer.problem}</span>
                  ) : (
                    <ul className="tags" aria-label={`Models ${providerLabel(offer.provider)} offers`}>
                      {offer.models.map((model) => (
                        <li key={model} className="tag">
                          {model}
                        </li>
                      ))}
                    </ul>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export default function Models() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const [until, setUntil] = useState(0);
  const { state, reload } = usePolled<ModelSettings>(
    workspaceId,
    () => api.modelSettings(workspaceId),
    // Read again for a little while after "Refresh", to show what the runner finds.
    () => Date.now() < until,
  );

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return <Notice title={state.notFound ? "Not found" : "The models could not be read"}>{state.message}</Notice>;
  }
  return (
    <main className="content wide">
      <h1>Settings</h1>
      <SettingsNav workspaceId={workspaceId} current="models" isOwner={role === "owner"} />
      <h2>Models</h2>
      <p className="lead">
        Which model does each role when this workspace generates tasks. They are chosen from what this installation
        offers; the installation keeps where its providers are, and its key.
      </p>
      <Form
        loaded={state.value}
        isOwner={role === "owner"}
        workspaceId={workspaceId}
        reload={() => {
          setUntil(Date.now() + REFRESH_WAIT_MS);
          reload();
        }}
      />
    </main>
  );
}
