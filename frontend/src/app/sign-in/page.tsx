"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError, type SignInOptions } from "@/api/client";
import { AuthShell } from "@/components/AuthShell";
import { useSession } from "@/components/session";

export default function SignIn() {
  const { session, refresh } = useSession();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  // What this installation offers beside signing in. Nothing is offered until it is known.
  const [offered, setOffered] = useState<SignInOptions>({ demo: false, sign_up: false, reset: false });

  useEffect(() => {
    // Already signed in: there is nothing to do here.
    if (session.status === "signed-in") router.replace("/");
  }, [session.status, router]);

  useEffect(() => {
    let current = true;
    api
      .signInOptions()
      .then((found) => {
        if (current) setOffered(found);
      })
      // Not known: the page offers signing in only, which always works.
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, []);

  async function signInWith(how: () => Promise<unknown>) {
    setBusy(true);
    setProblem("");
    try {
      await how();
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
    <AuthShell>
      <div className="sign-in-stack">
        <form
          className="sign-in-form"
          onSubmit={(event) => {
            event.preventDefault();
            void signInWith(() => api.signIn(email, password));
          }}
          aria-labelledby="sign-in-title"
        >
          <div>
            <h1 id="sign-in-title">Sign in</h1>
            <p className="muted">Welcome back. Sign in to your workspace.</p>
          </div>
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
          {offered.reset ? (
            <p className="small forgot">
              <Link className="link" href="/forgot-password">
                Forgot your password?
              </Link>
            </p>
          ) : null}
          {problem ? (
            <p role="alert" className="problem">
              {problem}
            </p>
          ) : null}
          <button type="submit" className="primary" disabled={busy}>
            {busy ? "Signing in" : "Sign in"}
          </button>
          {offered.sign_up ? (
            <p className="muted small">
              No account yet?{" "}
              <Link className="link" href="/sign-up">
                Create one
              </Link>
            </p>
          ) : (
            <p className="muted small">Accounts are made by the person who runs this installation.</p>
          )}
        </form>
        {offered.demo ? (
          <section className="demo-offer" aria-labelledby="demo-title">
            <h2 id="demo-title">Try the demo</h2>
            <p className="muted small">
              Look round a workspace on a made-up shop&apos;s database, shared by everyone trying it. No account or
              password is needed, and what it may spend is capped.
            </p>
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() => void signInWith(() => api.tryTheDemo())}
            >
              Try the demo
            </button>
          </section>
        ) : null}
      </div>
    </AuthShell>
  );
}
