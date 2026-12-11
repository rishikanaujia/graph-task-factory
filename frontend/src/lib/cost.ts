// How cost is said. Every figure is this application's count of tokens at the
// prices set for the installation: never a provider's bill, and never shown as
// whole when part of it is not known.

import type { Cost, Spent } from "@/api/client";
import { count } from "@/lib/connections";

export const NOT_A_BILL =
  "This is this application's count of tokens, at the prices set for this installation. It is not a provider's bill, and will differ from one.";

const KINDS: Record<string, string> = { run: "Runs", evaluation: "Evaluations", edit: "Edits and re-validations" };

export function kindLabel(kind: string): string {
  return KINDS[kind] ?? kind;
}

function requests(n: number): string {
  return `${count(n)} ${n === 1 ? "request" : "requests"}`;
}

/** What is not in a cost, as sentences; none when the cost is whole. */
export function leftOut(spent: Pick<Spent, "unpriced" | "unreported">): string[] {
  const said = [];
  if (spent.unpriced > 0) {
    said.push(`${requests(spent.unpriced)} went to a model with no price, so what ${spent.unpriced === 1 ? "it" : "they"} cost is not known.`);
  }
  if (spent.unreported > 0) {
    said.push(`${requests(spent.unreported)} came back with no token count, and ${spent.unreported === 1 ? "is" : "are"} in no total.`);
  }
  return said;
}

/**
 * A cost in a few words: "0.42 USD", "at least 0.42 USD" when part of it is not
 * in the figure, "Not known" when none of it could be costed, and "Nothing yet"
 * when no model was asked.
 */
export function costSays(spent: Spent, currency: string): string {
  if (spent.requests === 0) return "Nothing yet";
  if (spent.complete) return `${spent.cost} ${currency}`;
  // Every request unpriced: there is no figure to give, and 0.00 would read as free.
  if (spent.unpriced >= spent.requests) return "Not known";
  return `at least ${spent.cost} ${currency}`;
}

/** Where the month stands against the limit. */
export function monthSays(cost: Pick<Cost, "spent" | "limit" | "currency" | "limit_reached">): string {
  const spent = costSays(cost.spent, cost.currency);
  // A sentence of its own for each case: "Not known spent this month" is not one.
  const sofar =
    cost.spent.requests === 0
      ? "Nothing has been spent this month"
      : spent === "Not known"
        ? "What was spent this month is not known"
        : `${spent.charAt(0).toUpperCase()}${spent.slice(1)} spent this month`;
  if (cost.limit === null) return `${sofar}. No monthly limit is set.`;
  return `${sofar}, of a limit of ${cost.limit} ${cost.currency}.${cost.limit_reached ? " The limit is reached." : ""}`;
}

/** A month as "2026-11" said as "November 2026". */
export function monthLabel(month: string): string {
  const [year, number] = month.split("-").map(Number);
  if (!year || !number) return month;
  return new Date(Date.UTC(year, number - 1, 1)).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
}
