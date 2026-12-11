"use client";

// Who is signed in. Asked of the API once when the application opens, and
// again after signing in. Pages read it from here; none asks on its own.

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, ApiError, type Me } from "@/api/client";

export type SessionState =
  | { status: "loading" }
  | { status: "signed-out" }
  | { status: "signed-in"; me: Me }
  // The API could not be asked. Not the same as signed out: nobody is sent to sign in again for it.
  | { status: "failed"; message: string };

type SessionContext = {
  session: SessionState;
  /** Ask the API again who is signed in. */
  refresh: () => Promise<void>;
  /** End the session, here and on the server. */
  signOut: () => Promise<void>;
};

const Context = createContext<SessionContext | null>(null);

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<SessionState>({ status: "loading" });

  const refresh = useCallback(async () => {
    try {
      setSession({ status: "signed-in", me: await api.me() });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) setSession({ status: "signed-out" });
      else setSession({ status: "failed", message: error instanceof Error ? error.message : "Something went wrong." });
    }
  }, []);

  const signOut = useCallback(async () => {
    try {
      await api.signOut();
    } finally {
      // Whatever the server said, this browser no longer shows anyone's workspace.
      setSession({ status: "signed-out" });
    }
  }, []);

  useEffect(() => {
    // The first question, asked once when the application opens.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh]);

  const value = useMemo(() => ({ session, refresh, signOut }), [session, refresh, signOut]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useSession(): SessionContext {
  const value = useContext(Context);
  if (!value) throw new Error("useSession is used outside SessionProvider");
  return value;
}
