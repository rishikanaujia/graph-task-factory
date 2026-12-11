"use client";

// Opening a link sent by email: to finish signing up, or to choose a new
// password (slice R16). The link ends in `#` and a token, the part of an
// address a browser keeps to itself. This page reads it, takes it out of the
// address bar, and sends it only in the body of requests.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError, type LinkFor } from "@/api/client";
import { AuthShell } from "@/components/AuthShell";
import { useSession } from "@/components/session";

type Found =
  | { status: "reading" }
  | { status: "none" }
  | { status: "unusable"; message: string }
  | { status: "ready"; link: LinkFor };

export default function EmailLink() {
  const { refresh } = useSession();
  const router = useRouter();
  const [token, setToken] = useState("");
  const [found, setFound] = useState<Found>({ status: "reading" });
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  useEffect(() => {
    const given = window.location.hash.replace(/^#/, "");
    // Out of the address bar and the history at once: the token is kept only in this page's memory.
    window.history.replaceState(null, "", window.location.pathname);
    let current = true;
    async function read() {
      if (!given) return setFound({ status: "none" });
      setToken(given);
      try {
        const link = await api.lookAtLink(given);
        if (current) setFound({ status: "ready", link });
      } catch (error) {
        const message = error instanceof Error ? error.message : "This link cannot be used.";
        if (current) setFound({ status: "unusable", message });
      }
    }
    void read();
    return () => {
      current = false;
    };
  }, []);

  async function choose(event: React.FormEvent) {
    event.preventDefault();
    if (password !== again) {
      setProblem("The two passwords differ.");
      return;
    }
    setBusy(true);
    setProblem("");
    try {
      const used = await api.useLink(token, password);
      await refresh();
      router.replace(used.workspace_id ? `/w/${used.workspace_id}` : "/");
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      setBusy(false);
    }
  }

  if (found.status !== "ready") {
    return (
      <AuthShell>
        <div className="sign-in-form">
          <h1>Your link</h1>
          {found.status === "reading" ? (
            <p className="muted">Reading the link</p>
          ) : (
            <p role="alert" className="problem">
              {found.status === "none"
                ? "This address has no link in it. Open the whole link you were sent."
                : found.message}
            </p>
          )}
          <p className="muted small">
            <Link className="link" href="/sign-in">
              Back to sign in
            </Link>
          </p>
        </div>
      </AuthShell>
    );
  }
  const signingUp = found.link.kind === "sign_up";
  return (
    <AuthShell>
      <form className="sign-in-form" onSubmit={(event) => void choose(event)} aria-labelledby="link-title">
        <div>
          <h1 id="link-title">{signingUp ? "Finish signing up" : "Choose a new password"}</h1>
          <p className="muted">
            {signingUp
              ? `Choose a password for ${found.link.email}. You will then be signed in to a workspace of your own.`
              : `Choose a new password for ${found.link.email}. You will be signed out everywhere else.`}
          </p>
        </div>
        {/* The account's address, for a password manager. */}
        <input type="email" name="username" autoComplete="username" value={found.link.email} readOnly hidden />
        <label>
          {signingUp ? "Choose a password" : "New password"}
          <input
            type="password"
            name="new-password"
            autoComplete="new-password"
            required
            minLength={12}
            autoFocus
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            aria-describedby="password-hint"
          />
        </label>
        <label>
          The same again
          <input
            type="password"
            name="new-password-again"
            autoComplete="new-password"
            required
            value={again}
            onChange={(event) => setAgain(event.target.value)}
          />
        </label>
        <p id="password-hint" className="muted small">
          At least 12 characters.
        </p>
        {problem ? (
          <p role="alert" className="problem">
            {problem}
          </p>
        ) : null}
        <button type="submit" className="primary" disabled={busy}>
          {busy ? "Saving" : signingUp ? "Create my account" : "Save and sign in"}
        </button>
      </form>
    </AuthShell>
  );
}
