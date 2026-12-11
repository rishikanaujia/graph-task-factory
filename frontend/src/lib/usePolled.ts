"use client";

// Something read from the API and read again while it is still changing: a
// connection whose test is under way is asked about once a second until the
// test has ended. Nothing is asked again once it has.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/api/client";

/** How often something unfinished is asked about again, in milliseconds. */
export const POLL_MS = 1000;

export type Polled<T> =
  | { status: "loading" }
  | { status: "ready"; value: T }
  // `notFound` is the API's answer for what is not there and for what the person may not see.
  // `code` is the API's word for what went wrong, for a page that says different things for different reasons.
  | { status: "failed"; message: string; notFound: boolean; code: string };

/**
 * `load` is called when `key` changes, when `reload` is called, and every
 * POLL_MS while `unfinished` says the last answer is not final. A failure
 * while polling keeps the last good answer on screen and tries again.
 */
export function usePolled<T>(
  key: string,
  load: () => Promise<T>,
  unfinished: (value: T) => boolean,
): { state: Polled<T>; reload: () => void } {
  const [state, setState] = useState<Polled<T>>({ status: "loading" });
  const [turn, setTurn] = useState(0);
  // The latest functions, so that a new closure on each render does not start a new request.
  const latest = useRef({ load, unfinished });
  useEffect(() => {
    latest.current = { load, unfinished };
  });

  useEffect(() => {
    let current = true;
    latest.current.load().then(
      (value) => current && setState({ status: "ready", value }),
      (error: unknown) =>
        current &&
        setState((was) =>
          was.status === "ready" && !(error instanceof ApiError && error.status === 404)
            ? was
            : {
                status: "failed",
                message: error instanceof Error ? error.message : "Something went wrong.",
                notFound: error instanceof ApiError && error.status === 404,
                code: error instanceof ApiError ? error.code : "",
              },
        ),
    );
    return () => {
      current = false;
    };
  }, [key, turn]);

  const waiting = state.status === "ready" && unfinished(state.value);
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(() => setTurn((n) => n + 1), POLL_MS);
    return () => clearTimeout(timer);
  }, [waiting, turn, state]);

  const reload = useCallback(() => setTurn((n) => n + 1), []);
  return { state, reload };
}
