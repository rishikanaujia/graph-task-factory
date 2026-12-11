"use client";

// The form a connection is added and changed with.
//
// The password field is never filled in by the application: a stored password
// is not sent to the browser. When changing a connection it may be left empty
// to keep the stored one, unless the host, the port, the account or the
// encryption changes; the API then asks for it, and its sentence is shown.

import Link from "next/link";
import { useId, useState } from "react";
import { ApiError, type Connection, type ConnectionChange, type NewConnection } from "@/api/client";
import { DATABASE_TYPES, defaultPort, typeLabel } from "@/lib/connections";

type Fields = {
  name: string;
  type: string;
  host: string;
  port: string;
  database: string;
  schema_name: string;
  account: string;
  password: string;
  encrypted: boolean;
};

type Props =
  | { existing?: undefined; cancelTo: string; onSave: (fields: NewConnection) => Promise<void> }
  | { existing: Connection; cancelTo: string; onSave: (changes: ConnectionChange) => Promise<void> };

function start(existing?: Connection): Fields {
  return {
    name: existing?.name ?? "",
    type: existing?.type ?? DATABASE_TYPES[0].value,
    host: existing?.host ?? "",
    port: String(existing?.port ?? DATABASE_TYPES[0].port),
    database: existing?.database ?? "",
    schema_name: existing?.schema_name ?? "",
    account: existing?.account ?? "",
    password: "",
    encrypted: existing?.encrypted ?? true,
  };
}

/** Only what differs from the stored connection; a password only when one was typed. */
function changes(existing: Connection, fields: Fields): ConnectionChange {
  const changed: ConnectionChange = {};
  if (fields.name.trim() !== existing.name) changed.name = fields.name;
  if (fields.host.trim() !== existing.host) changed.host = fields.host;
  if (Number(fields.port) !== existing.port) changed.port = Number(fields.port);
  if (fields.database.trim() !== existing.database) changed.database = fields.database;
  if (fields.schema_name.trim() !== existing.schema_name) changed.schema_name = fields.schema_name;
  if (fields.account.trim() !== existing.account) changed.account = fields.account;
  if (fields.encrypted !== existing.encrypted) changed.encrypted = fields.encrypted;
  if (fields.password) changed.password = fields.password;
  return changed;
}

export function ConnectionForm(props: Props) {
  const { existing, cancelTo } = props;
  const [fields, setFields] = useState<Fields>(() => start(existing));
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const hint = useId();
  const tlsHint = useId();

  function set<K extends keyof Fields>(key: K, value: Fields[K]) {
    setFields((was) => ({ ...was, [key]: value }));
  }

  function setType(type: string) {
    setFields((was) => ({
      ...was,
      type,
      // The usual port follows the type until the person has typed another.
      port: was.port === String(defaultPort(was.type)) ? String(defaultPort(type)) : was.port,
      schema_name: type === "postgresql" ? was.schema_name : "",
    }));
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      if (props.existing) {
        await props.onSave(changes(props.existing, fields));
      } else {
        const { port, ...rest } = fields;
        await props.onSave({ ...rest, port: Number(port) });
      }
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      setBusy(false);
    }
  }

  return (
    <form className="form" onSubmit={submit}>
      {existing ? (
        <p className="field">
          <span className="field-label">Type</span>
          <span>{typeLabel(existing.type)}. A connection&apos;s type cannot be changed.</span>
        </p>
      ) : (
        <label className="field">
          <span className="field-label">Type</span>
          <select value={fields.type} onChange={(event) => setType(event.target.value)}>
            {DATABASE_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
        </label>
      )}
      <label className="field">
        <span className="field-label">Name</span>
        <input required maxLength={128} value={fields.name} onChange={(event) => set("name", event.target.value)} />
      </label>
      <div className="field-row">
        <label className="field">
          <span className="field-label">Host</span>
          <input
            required
            autoCapitalize="none"
            spellCheck={false}
            value={fields.host}
            onChange={(event) => set("host", event.target.value)}
          />
        </label>
        <label className="field field-narrow">
          <span className="field-label">Port</span>
          <input
            required
            type="number"
            min={1024}
            max={65535}
            value={fields.port}
            onChange={(event) => set("port", event.target.value)}
          />
        </label>
      </div>
      <label className="field">
        <span className="field-label">Database</span>
        <input
          required
          autoCapitalize="none"
          spellCheck={false}
          value={fields.database}
          onChange={(event) => set("database", event.target.value)}
        />
      </label>
      {fields.type === "postgresql" ? (
        <label className="field">
          <span className="field-label">Schema</span>
          <input
            autoCapitalize="none"
            spellCheck={false}
            placeholder="public"
            value={fields.schema_name}
            onChange={(event) => set("schema_name", event.target.value)}
          />
        </label>
      ) : null}
      <label className="field">
        <span className="field-label">Account</span>
        <input
          required
          autoCapitalize="none"
          spellCheck={false}
          autoComplete="off"
          value={fields.account}
          onChange={(event) => set("account", event.target.value)}
        />
      </label>
      <label className="field">
        <span className="field-label">Password</span>
        <input
          type="password"
          // Not a password of this site: a browser should neither fill it in nor offer to keep it.
          autoComplete="new-password"
          required={!existing}
          aria-describedby={hint}
          value={fields.password}
          onChange={(event) => set("password", event.target.value)}
        />
        <span id={hint} className="field-hint">
          {existing
            ? "Leave empty to keep the stored password. It is needed again when the host, the port, the account or the encryption changes."
            : "Stored sealed. It is never shown again, here or anywhere."}{" "}
          An account that can only read is best.
        </span>
      </label>
      <label className="check">
        <input
          type="checkbox"
          checked={fields.encrypted}
          aria-describedby={tlsHint}
          onChange={(event) => set("encrypted", event.target.checked)}
        />
        <span>Encrypt the connection to the database</span>
      </label>
      <p id={tlsHint} className="field-hint">
        Stops someone listening on the network. It does not yet prove which server answered. Turn it off only
        for a database that offers no encryption.
      </p>
      {problem ? (
        <p role="alert" className="problem">
          {problem}
        </p>
      ) : null}
      <div className="actions">
        <button type="submit" className="primary" disabled={busy}>
          {busy ? "Saving" : existing ? "Save changes" : "Add and test"}
        </button>
        <Link href={cancelTo} className="secondary">
          Cancel
        </Link>
      </div>
    </form>
  );
}
