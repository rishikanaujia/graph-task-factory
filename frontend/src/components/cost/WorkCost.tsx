// What one run, evaluation or edit cost: by model, with what is not in the figure.

import type { WorkCost as Found } from "@/api/client";
import { count } from "@/lib/connections";
import { costSays, leftOut, NOT_A_BILL } from "@/lib/cost";

type Props = { cost: Found; what: string; heading?: boolean };

export function WorkCost({ cost, what, heading = true }: Props) {
  const missing = leftOut(cost);
  return (
    <section aria-label="What it cost">
      {heading ? <h2>What it cost</h2> : null}
      {cost.requests === 0 ? (
        <p className="muted">No model has been asked for this {what} yet, so nothing is counted.</p>
      ) : (
        <>
          <p>
            <strong>{costSays(cost, cost.currency)}</strong>
            {cost.for_each_accepted_task ? (
              <span className="muted">
                {" "}
                · {cost.for_each_accepted_task} {cost.currency} for each accepted task
              </span>
            ) : null}
          </p>
          {/* On a page of its own the table is a card; inside another card it is plain. */}
          <table className={heading ? "table" : "table compact"}>
            <thead>
              <tr>
                <th scope="col">Model</th>
                <th scope="col" className="number">
                  Requests
                </th>
                <th scope="col" className="number">
                  Tokens sent
                </th>
                <th scope="col" className="number">
                  Tokens received
                </th>
                <th scope="col" className="number">
                  Cost
                </th>
              </tr>
            </thead>
            <tbody>
              {cost.lines.map((line) => (
                <tr key={`${line.provider} ${line.model}`}>
                  <th scope="row">
                    {line.model} <span className="muted">({line.provider})</span>
                  </th>
                  <td className="number">{count(line.requests)}</td>
                  <td className="number">{count(line.sent)}</td>
                  <td className="number">{count(line.received)}</td>
                  <td className="number">{costSays(line, cost.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {missing.map((sentence) => (
            <p className="muted small" key={sentence}>
              {sentence}
            </p>
          ))}
          <p className="muted small">{NOT_A_BILL}</p>
        </>
      )}
    </section>
  );
}
