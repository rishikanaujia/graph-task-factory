// One test of a connection, in words: what was reached, what can be read,
// whether the account could write, and how long it took. Everything the API
// said is shown as text.

import type { ConnectionTest } from "@/api/client";
import { ago, known, testState } from "@/lib/connections";
import { TestState } from "./TestState";

export function TestResult({ test }: { test: ConnectionTest }) {
  const state = testState(test);
  return (
    <div className="result" aria-live="polite">
      <p className="result-head">
        <TestState test={test} />
        <span className="muted small">
          {state === "testing" ? "Started" : "Tested"} {ago(test.finished_at ?? test.requested_at)}
        </span>
      </p>
      {state === "testing" ? (
        <p>The connection is being tested. This usually takes a few seconds.</p>
      ) : (
        <p className="result-detail">{test.detail}</p>
      )}
      {test.can_write ? (
        <p className="warning" role="note">
          <strong>This account can write to the database.</strong> {test.write_reason}. Only reads are ever sent,
          but an account that can only read is the stronger guarantee.
        </p>
      ) : null}
      {test.server_version !== null && test.server_version !== undefined ? (
        <dl className="facts">
          <div>
            <dt>Can write</dt>
            <dd>
              {known(test.can_write)}
              {test.can_write === null && test.write_reason ? `. ${test.write_reason}` : ""}
            </dd>
          </div>
          <div>
            <dt>Connection encrypted</dt>
            <dd>{known(test.was_encrypted)}</dd>
          </div>
          <div>
            <dt>Server version</dt>
            <dd>{test.server_version}</dd>
          </div>
          <div>
            <dt>Took</dt>
            <dd>{test.seconds === null || test.seconds === undefined ? "Not known" : `${test.seconds.toFixed(1)} s`}</dd>
          </div>
        </dl>
      ) : null}
    </div>
  );
}
