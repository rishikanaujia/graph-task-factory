"use client";

// A workspace's settings. So far: how personal data is recognised and handled.
// Every member may read them; only an owner may change them, and the API is
// what enforces that. A change takes effect at each connection's next build,
// which the page says, and shows for each connection.

import { Empty } from "@/components/Empty";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useId, useState } from "react";
import { api, ApiError, type PersonalData } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { SettingsNav } from "@/components/settings/SettingsNav";
import { count } from "@/lib/connections";
import { usePolled } from "@/lib/usePolled";

/** The words as text for editing: one to a line. */
function asText(words: string[]): string {
  return words.join("\n");
}

/** What was typed as a list of words: split at new lines, commas and spaces; blanks dropped. */
function asWords(text: string): string[] {
  return text.split(/[\s,]+/).filter((w) => w !== "");
}

function Form({ loaded, isOwner, workspaceId }: { loaded: PersonalData; isOwner: boolean; workspaceId: string }) {
  const [saved, setSaved] = useState(loaded);
  const [detect, setDetect] = useState(loaded.detect);
  const [words, setWords] = useState(() => asText(loaded.name_words));
  const [byValues, setByValues] = useState(loaded.by_values);
  const [hideNames, setHideNames] = useState(loaded.hide_names);
  const [joinKeys, setJoinKeys] = useState(loaded.join_keys);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [done, setDone] = useState(false);
  const wordsHint = useId();

  async function save(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    setDone(false);
    try {
      const now = await api.setPersonalData(workspaceId, {
        detect,
        name_words: asWords(words),
        by_values: byValues,
        hide_names: hideNames,
        join_keys: joinKeys,
      });
      setSaved(now);
      // Shown as the server kept them: trimmed, lower-cased, each once.
      setWords(asText(now.name_words));
      setDone(true);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  const base = `/w/${workspaceId}/connections`;
  return (
    <>
      <form className="form" onSubmit={save} aria-labelledby="personal-data">
        <h2 id="personal-data">Personal data</h2>
        <p>
          A build marks columns that look like personal data, by fixed rules and never by a model. A marked
          column&apos;s values are not indexed, are not sent to a model and are not used in a task. This lowers
          what is exposed. It is not a guarantee: personal data with no fixed shape, such as people&apos;s names
          and free text, is not recognised.
        </p>
        {isOwner ? null : <p className="pending">Only an owner of this workspace can change these.</p>}

        <label className="check">
          <input type="checkbox" checked={detect} disabled={!isOwner} onChange={(e) => setDetect(e.target.checked)} />
          <span>Detect personal data</span>
        </label>
        {detect ? null : (
          <p className="warning" role="note">
            With detection off, the next build of each connection marks no column by these rules. Values of
            columns that are marked today will be indexed, shown to members and sent to the model. Columns a
            person marked stay marked.
          </p>
        )}

        <label className="field">
          <span className="field-label">Words in a column&apos;s name that mark it</span>
          <textarea
            rows={6}
            spellCheck={false}
            autoCapitalize="none"
            aria-describedby={wordsHint}
            disabled={!isOwner || !detect}
            value={words}
            onChange={(e) => setWords(e.target.value)}
          />
        </label>
        {/* Outside the label, so that the label is the field's name and this is its description. */}
        <p id={wordsHint} className="field-hint">
          One to a line. A word matches a whole word of a column&apos;s name, and its plural: “email” marks
          email_address and Emails, not emailed.{" "}
          {isOwner ? (
            <button type="button" className="link" onClick={() => setWords(asText(saved.default_name_words))}>
              Put the usual words back
            </button>
          ) : null}
        </p>

        <label className="check">
          <input
            type="checkbox"
            checked={byValues}
            disabled={!isOwner || !detect}
            onChange={(e) => setByValues(e.target.checked)}
          />
          <span>Also examine values</span>
        </label>
        <p className="field-hint">
          A sample of a text column&apos;s values is read and tested for the shape of an email address, a phone
          number, or a card or identity number, and then discarded.
        </p>

        <label className="check">
          <input type="checkbox" checked={hideNames} disabled={!isOwner} onChange={(e) => setHideNames(e.target.checked)} />
          <span>Keep marked columns&apos; names from the model too</span>
        </label>
        <p className="field-hint">Their values are always kept from it. This is used when tasks are generated.</p>

        <label className="check">
          <input type="checkbox" checked={joinKeys} disabled={!isOwner} onChange={(e) => setJoinKeys(e.target.checked)} />
          <span>A marked column may be a join key</span>
        </label>
        <p className="field-hint">
          A join compares values inside the database and reads none out. With this off, a join on a marked column
          is not used unless a person confirmed it.
        </p>

        {problem ? (
          <p role="alert" className="problem">
            {problem}
          </p>
        ) : null}
        {done ? (
          <p className="pending" role="status">
            Saved. The settings take effect at each connection&apos;s next build.
          </p>
        ) : null}
        {isOwner ? (
          <div className="actions">
            <button type="submit" className="primary" disabled={busy}>
              {busy ? "Saving" : "Save settings"}
            </button>
          </div>
        ) : null}
      </form>

      <h2>What each connection&apos;s graph marked</h2>
      {saved.connections.length === 0 ? (
        <Empty action={{ href: `/w/${workspaceId}/connections`, label: "Go to connections" }}>
          There is no connection yet.
        </Empty>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Connection</th>
              <th scope="col" className="number">
                By name
              </th>
              <th scope="col" className="number">
                By values
              </th>
              <th scope="col" className="number">
                By a person
              </th>
              <th scope="col">Built with these settings</th>
            </tr>
          </thead>
          <tbody>
            {saved.connections.map((c) => (
              <tr key={c.id}>
                <th scope="row">
                  <Link className="link" href={`${base}/${c.id}`}>
                    {c.name}
                  </Link>
                </th>
                {c.has_graph ? (
                  <>
                    <td className="number">{count(c.by_name ?? 0)}</td>
                    <td className="number">{count(c.by_values ?? 0)}</td>
                    <td className="number">{count(c.by_person ?? 0)}</td>
                    <td>{c.built_with_these ? "Yes" : "No: build again to apply them"}</td>
                  </>
                ) : (
                  <td colSpan={4} className="muted">
                    No graph has been built
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export default function Settings() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const { state } = usePolled(workspaceId, () => api.personalData(workspaceId), () => false);

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return <Notice title={state.notFound ? "Not found" : "The settings could not be read"}>{state.message}</Notice>;
  }
  return (
    <main className="content">
      <h1>Settings</h1>
      <SettingsNav workspaceId={workspaceId} current="" isOwner={role === "owner"} />
      <Form loaded={state.value} isOwner={role === "owner"} workspaceId={workspaceId} />
    </main>
  );
}
