"use client";

// Signing up (slice R16). A person gives their name and address and is sent a
// link; the answer is the same whether or not the address has an account, so
// this page says only that a link has been sent if the address can be used.

import Link from "next/link";
import { useState } from "react";
import { api, ApiError } from "@/api/client";
import { AuthShell } from "@/components/AuthShell";

export default function SignUp() {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [sent, setSent] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      setSent((await api.signUp(email, name)).message);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell>
      <form className="sign-in-form" onSubmit={(event) => void submit(event)} aria-labelledby="sign-up-title">
        <div>
          <h1 id="sign-up-title">Create an account</h1>
          <p className="muted">
            You will be sent a link to choose a password. Your account comes with a workspace of your own.
          </p>
        </div>
        {sent ? (
          <p role="status" className="notice-box">
            {sent} Check your inbox, and your spam folder.
          </p>
        ) : (
          <>
            <label>
              Your name
              <input
                name="name"
                autoComplete="name"
                required
                maxLength={200}
                autoFocus
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </label>
            <label>
              Email address
              <input
                type="email"
                name="email"
                autoComplete="email"
                required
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
          Already have an account?{" "}
          <Link className="link" href="/sign-in">
            Sign in
          </Link>
        </p>
      </form>
    </AuthShell>
  );
}
