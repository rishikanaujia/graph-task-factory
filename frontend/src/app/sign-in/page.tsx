"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError } from "@/api/client";
import { useSession } from "@/components/session";

export default function SignIn() {
  const { session, refresh } = useSession();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  useEffect(() => {
    // Already signed in: there is nothing to do here.
    if (session.status === "signed-in") router.replace("/");
  }, [session.status, router]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      await api.signIn(email, password);
      await refresh();
      router.replace("/");
    } catch (error) {
      // The API's sentence is the same whatever was wrong; it is shown as it is.
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="sign-in">
      <form className="card" onSubmit={submit} aria-labelledby="sign-in-title">
        <h1 id="sign-in-title">Sign in</h1>
        <p className="muted">Graph Task Factory</p>
        <label>
          Email address
          <input
            type="email"
            name="email"
            autoComplete="username"
            required
            autoFocus
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            name="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        {problem ? (
          <p role="alert" className="problem">
            {problem}
          </p>
        ) : null}
        <button type="submit" className="primary" disabled={busy}>
          {busy ? "Signing in" : "Sign in"}
        </button>
        <p className="muted small">Accounts are made by the person who runs this installation.</p>
      </form>
    </main>
  );
}
