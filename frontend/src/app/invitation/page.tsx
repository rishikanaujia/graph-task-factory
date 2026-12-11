"use client";

// Accepting an invitation. The link an owner sent ends in `#` and a token: the
// part of an address a browser keeps to itself. This page reads it, takes it
// out of the address bar, and sends it only in the body of requests.
//
// An invitation is for one email address. A person with no account chooses a
// name and a password; a person with one signs in, here, as that address.

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError, type InvitationFor } from "@/api/client";
import { useSession } from "@/components/session";

type Found = { status: "reading" } | { status: "none" } | { status: "unusable"; message: string } | { status: "ready"; invitation: InvitationFor };

export default function InvitationPage() {
  const { session, refresh, signOut } = useSession();
  const router = useRouter();
  const [token, setToken] = useState("");
  const [found, setFound] = useState<Found>({ status: "reading" });
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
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
        const invitation = await api.lookAtInvitation(given);
        if (current) setFound({ status: "ready", invitation });
      } catch (error) {
        const message = error instanceof Error ? error.message : "This invitation cannot be used.";
        if (current) setFound({ status: "unusable", message });
      }
    }
    void read();
    return () => {
      current = false;
    };
  }, []);

  if (found.status === "reading" || session.status === "loading") {
    return (
      <main className="sign-in">
        <div className="card">
          <h1>Invitation</h1>
          <p className="muted">Reading the invitation</p>
        </div>
      </main>
    );
  }
  if (found.status !== "ready") {
    return (
      <main className="sign-in">
        <div className="card">
          <h1>Invitation</h1>
          <p role="alert" className="problem">
            {found.status === "none"
              ? "This address has no invitation in it. Open the whole link you were sent."
              : found.message}
          </p>
        </div>
      </main>
    );
  }
  const invitation = found.invitation;
  const signedInAs = session.status === "signed-in" ? session.me.user.email : "";
  const asAnother = signedInAs !== "" && signedInAs !== invitation.email;

  async function accept(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      if (!signedInAs && invitation.has_account) await api.signIn(invitation.email, password);
      const joined = await api.acceptInvitation(
        token,
        !signedInAs && !invitation.has_account ? { name, password } : undefined,
      );
      await refresh();
      router.replace(`/w/${joined.workspace_id}`);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      setPassword("");
      setBusy(false);
    }
  }

  return (
    <main className="sign-in">
      <form className="card" onSubmit={(event) => void accept(event)} aria-labelledby="invitation-title">
        <h1 id="invitation-title">Join {invitation.workspace}</h1>
        <p className="muted">
          You are invited to the workspace {invitation.workspace} as {/^[aeiou]/.test(invitation.role) ? "an" : "a"}{" "}
          {invitation.role}, as {invitation.email}.
        </p>
        {asAnother ? (
          <>
            <p role="alert" className="problem">
              You are signed in as {signedInAs}. This invitation is for {invitation.email}, and only that address
              can accept it.
            </p>
            <button type="button" className="secondary" onClick={() => void signOut()}>
              Sign out, to accept as {invitation.email}
            </button>
          </>
        ) : (
          <>
            {!signedInAs && !invitation.has_account ? (
              <>
                <label>
                  Your name
                  <input name="name" autoComplete="name" required autoFocus value={name} onChange={(event) => setName(event.target.value)} />
                </label>
                {/* The account's address, for a password manager: without it, a browser keeps the
                    person's name as what they sign in with. */}
                <label>
                  Email address
                  <input type="email" name="username" autoComplete="username" value={invitation.email} readOnly />
                </label>
                <label>
                  Choose a password
                  <input
                    type="password"
                    name="new-password"
                    autoComplete="new-password"
                    required
                    minLength={12}
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                    aria-describedby="password-hint"
                  />
                </label>
                <p className="muted small" id="password-hint">
                  At least 12 characters. An account is made for {invitation.email}.
                </p>
              </>
            ) : null}
            {!signedInAs && invitation.has_account ? (
              <label>
                Password for {invitation.email}
                <input
                  type="password"
                  name="password"
                  autoComplete="current-password"
                  required
                  autoFocus
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                />
              </label>
            ) : null}
            {problem ? (
              <p role="alert" className="problem">
                {problem}
              </p>
            ) : null}
            <button type="submit" className="primary" disabled={busy}>
              {busy ? "Joining" : signedInAs || !invitation.has_account ? "Join the workspace" : "Sign in and join"}
            </button>
          </>
        )}
      </form>
    </main>
  );
}
