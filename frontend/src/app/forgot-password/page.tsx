"use client";

// A forgotten password (slice R16). A link to choose a new one is sent to the
// address if it has an account that can sign in; the answer is the same either
// way, so this page cannot be used to learn who has an account.

import Link from "next/link";
import { useState } from "react";
import { api, ApiError } from "@/api/client";
import { AuthShell } from "@/components/AuthShell";

export default function ForgotPassword() {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [sent, setSent] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      setSent((await api.forgotPassword(email)).message);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell>
      <form className="sign-in-form" onSubmit={(event) => void submit(event)} aria-labelledby="forgot-title">
        <div>
          <h1 id="forgot-title">Forgot your password?</h1>
          <p className="muted">Give your address, and you will be sent a link to choose a new password.</p>
        </div>
        {sent ? (
          <p role="status" className="notice-box">
            {sent} Check your inbox, and your spam folder.
          </p>
        ) : (
          <>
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
            {problem ? (
              <p role="alert" className="problem">
                {problem}
              </p>
            ) : null}
            <button type="submit" className="primary" disabled={busy}>
              {busy ? "Sending" : "Send me a link"}
            </button>
          </>
        )}
        <p className="muted small">
          <Link className="link" href="/sign-in">
            Back to sign in
          </Link>
        </p>
      </form>
    </AuthShell>
  );
}
