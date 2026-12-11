// How a connection's latest test stands, in a few words and a colour. The
// colour is never the only sign: the words say the same.

import type { ConnectionTest } from "@/api/client";
import { testLabel, testState } from "@/lib/connections";

export function TestState({ test }: { test: ConnectionTest | null | undefined }) {
  return <span className={`state state-${testState(test)}`}>{testLabel(test)}</span>;
}
