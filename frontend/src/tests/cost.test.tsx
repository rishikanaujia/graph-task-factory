// The Cost page and how cost is said, with the API replaced by fixed answers.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import CostPage from "@/app/w/[workspaceId]/settings/cost/page";
import { MonthCost } from "@/components/cost/MonthCost";
import { SessionProvider } from "@/components/session";
import { costSays, kindLabel, leftOut, monthLabel, monthSays } from "@/lib/cost";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useParams: () => ({ workspaceId: "w-1" }),
  useSelectedLayoutSegment: () => "settings",
}));

const URL = "/api/workspaces/w-1/cost";
const NOTHING = { requests: 0, sent: 0, received: 0, cost: "0.00", unpriced: 0, unreported: 0, complete: true };
const SPENT = { requests: 41, sent: 17216, received: 1999, cost: "3.78", unpriced: 0, unreported: 0, complete: true };
const COST = {
  currency: "USD",
  month: "2026-12",
  spent: SPENT,
  limit: "5.00",
  limit_reached: false,
  ceiling: null,
  by_kind: [
    { ...SPENT, kind: "run", requests: 38, cost: "3.50" },
    { ...SPENT, kind: "edit", requests: 3, cost: "0.28" },
  ],
  by_model: [{ ...SPENT, provider: "litellm", model: "big" }],
  earlier: [{ ...SPENT, month: "2026-11", requests: 12, cost: "1.10" }],
  prices: [{ provider: "litellm", model: "big", sent: "2.50", received: "10.00", since: "2026-12-01T09:00:00Z" }],
  no_price: [],
};

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer>;
let sent: { method: string; path: string; body?: Record<string, unknown> }[];

function answer(status: number, body?: unknown): Answer {
  return { status, body };
}

function as(role: string) {
  answers["GET /api/me"] = answer(200, {
    user: { id: "u-1", email: "ada@example.com", name: "Ada" },
    workspaces: [{ id: "w-1", name: "Analytics", role }],
  });
}

beforeEach(() => {
  sent = [];
  answers = { [`GET ${URL}`]: answer(200, COST) };
  as("owner");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    if (method !== "GET") sent.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(JSON.stringify(found.body), { status: found.status });
  });
});

function open(page: React.ReactNode = <CostPage />) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

describe("how cost is said", () => {
  it("never shows part of a cost as the whole of it, or an unknown cost as nothing", () => {
    expect(costSays(NOTHING, "USD")).toBe("Nothing yet");
    expect(costSays(SPENT, "USD")).toBe("3.78 USD");
    expect(costSays({ ...SPENT, unreported: 2, complete: false }, "USD")).toBe("at least 3.78 USD");
    expect(costSays({ ...SPENT, unpriced: 5, complete: false }, "EUR")).toBe("at least 3.78 EUR");
    // Every request went to a model with no price: there is no figure, and 0.00 would read as free.
    expect(costSays({ ...SPENT, requests: 4, cost: "0.00", unpriced: 4, complete: false }, "USD")).toBe("Not known");
    // A price of nothing, set on purpose, is a cost of nothing.
    expect(costSays({ ...SPENT, cost: "0.00" }, "USD")).toBe("0.00 USD");
    expect(leftOut(SPENT)).toEqual([]);
    expect(leftOut({ unpriced: 1, unreported: 2 })).toEqual([
      "1 request went to a model with no price, so what it cost is not known.",
      "2 requests came back with no token count, and are in no total.",
    ]);
  });

  it("says where the month stands against the limit, and names months and kinds of work", () => {
    expect(monthSays(COST)).toBe("3.78 USD spent this month, of a limit of 5.00 USD.");
    expect(monthSays({ ...COST, limit: null })).toBe("3.78 USD spent this month. No monthly limit is set.");
    expect(monthSays({ ...COST, limit: "3.00", limit_reached: true })).toMatch(/of a limit of 3.00 USD. The limit is reached.$/);
    expect(monthSays({ ...COST, spent: NOTHING, limit: null })).toBe("Nothing has been spent this month. No monthly limit is set.");
    expect(monthSays({ ...COST, spent: { ...SPENT, unreported: 1, complete: false } })).toMatch(/^At least 3.78 USD spent this month/);
    const unknown = { ...SPENT, requests: 4, cost: "0.00", unpriced: 4, complete: false };
    expect(monthSays({ ...COST, spent: unknown, limit: null })).toBe("What was spent this month is not known. No monthly limit is set.");
    expect(monthLabel("2026-11")).toBe("November 2026");
    expect(monthLabel("soon")).toBe("soon");
    expect([kindLabel("run"), kindLabel("edit"), kindLabel("other")]).toEqual(["Runs", "Edits and re-validations", "other"]);
  });
});

describe("the Cost page", () => {
  it("shows the month against the limit, by kind and by model, earlier months and the prices, and says it is no bill", async () => {
    open();
    const month = await screen.findByRole("generic", { name: "This month" });
    expect(month).toHaveTextContent("December 2026");
    expect(month).toHaveTextContent("3.78 USD spent this month, of a limit of 5.00 USD.");
    expect(screen.getByRole("progressbar", { name: "Spent of the limit" })).toHaveAttribute("value", "3.78");
    expect(screen.getByText(/It is not a provider's bill, and will differ from one/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Cost" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("row", { name: /^Runs 38 .* 3.50 USD$/ })).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /^Edits and re-validations 3 .* 0.28 USD$/ })).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /^big \(litellm\) 41 17,216 1,999 3.78 USD$/ })).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /^November 2026 12 .* 1.10 USD$/ })).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /^big \(litellm\) 2.50 USD 10.00 USD 1 December 2026$/ })).toBeInTheDocument();
    expect(screen.getByText(/work already counted keeps the price it was counted at/)).toBeInTheDocument();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it("lets an owner set the limit and remove it, and shows a refusal from the server", async () => {
    answers[`PUT ${URL}/limit`] = answer(200, { ...COST, limit: "25.50" });
    open();
    const field = await screen.findByLabelText("Monthly limit, in USD");
    expect(field).toHaveValue("5.00");
    await userEvent.clear(field);
    await userEvent.click(screen.getByRole("button", { name: "Set limit" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Type an amount");
    expect(sent).toEqual([]);
    await userEvent.type(field, " 25.5 ");
    await userEvent.click(screen.getByRole("button", { name: "Set limit" }));
    expect(await screen.findByRole("status")).toHaveTextContent("The limit is 25.50 USD a month.");
    expect(screen.getByRole("generic", { name: "This month" })).toHaveTextContent("of a limit of 25.50 USD.");
    expect(field).toHaveValue("25.50");

    answers[`PUT ${URL}/limit`] = answer(200, { ...COST, limit: null });
    await userEvent.click(screen.getByRole("button", { name: "Remove limit" }));
    expect(await screen.findByRole("status")).toHaveTextContent("The limit is removed. Cost is still counted.");
    expect(screen.queryByRole("button", { name: "Remove limit" })).not.toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(sent.map((s) => s.body)).toEqual([{ limit: "25.5" }, { limit: null }]);

    answers[`PUT ${URL}/limit`] = answer(422, { error: { code: "invalid_limit", message: "A monthly limit must be a number, such as 2.50." } });
    await userEvent.type(field, "plenty");
    await userEvent.click(screen.getByRole("button", { name: "Set limit" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("A monthly limit must be a number");
  });

  it("says the ceiling, and offers no way to remove the limit under one", async () => {
    answers[`GET ${URL}`] = answer(200, { ...COST, limit: "1.00", ceiling: "1.00" });
    open();
    expect(await screen.findByText(/It can be at most 1.00 USD a month, and cannot be removed\./)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Set limit" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove limit" })).not.toBeInTheDocument();
  });

  it("gives everyone else the figures and the limit to read, and nothing to change", async () => {
    as("editor");
    open();
    expect(await screen.findByText(/5.00 USD a month. Only an owner of this workspace changes it/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Monthly limit, in USD")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Set limit" })).not.toBeInTheDocument();
    expect(screen.getByRole("row", { name: /^Runs 38/ })).toBeInTheDocument();
  });

  it("says what a reached limit does, and that a model with no price is not counted and cannot be used under a limit", async () => {
    const partly = { ...SPENT, unpriced: 6, complete: false };
    answers[`GET ${URL}`] = answer(200, {
      ...COST,
      spent: partly,
      limit: "3.00",
      limit_reached: true,
      by_model: [...COST.by_model, { ...NOTHING, provider: "ollama", model: "qwen3:8b", requests: 6, unpriced: 6, complete: false }],
      no_price: [{ provider: "ollama", model: "qwen3:8b" }],
    });
    open();
    const month = await screen.findByRole("generic", { name: "This month" });
    expect(month).toHaveTextContent("Limit reached");
    expect(month).toHaveTextContent("At least 3.78 USD spent this month, of a limit of 3.00 USD. The limit is reached.");
    expect(month).toHaveTextContent("6 requests went to a model with no price, so what they cost is not known.");
    const notes = screen.getAllByRole("note");
    expect(notes[0]).toHaveTextContent("New work that asks a model is refused");
    expect(notes[0]).toHaveTextContent("stops before its next task, keeping what it decided");
    expect(notes[1]).toHaveTextContent("No price is set for qwen3:8b (ollama).");
    expect(notes[1]).toHaveTextContent("With a limit set, work that would use it is refused");
    expect(notes[1]).toHaveTextContent("gtf-admin set-price");
    expect(screen.getByRole("row", { name: /^qwen3:8b \(ollama\) 6 0 0 Not known$/ })).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("says so when nothing has been asked and no price is set", async () => {
    answers[`GET ${URL}`] = answer(200, { ...COST, spent: NOTHING, limit: null, by_kind: [], by_model: [], earlier: [], prices: [] });
    open();
    expect(await screen.findByText("Nothing has been spent this month. No monthly limit is set.")).toBeInTheDocument();
    expect(screen.getByText("No model has been asked this month.")).toBeInTheDocument();
    expect(screen.getByText("None with any work.")).toBeInTheDocument();
    expect(screen.getByText("No price is set on this installation.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "This month, by model" })).not.toBeInTheDocument();
  });

  it("says not found for a workspace a person is not in", async () => {
    answers[`GET ${URL}`] = answer(404, { error: { code: "not_found", message: "Not found." } });
    open();
    expect(await screen.findByText("Not found")).toBeInTheDocument();
  });
});

describe("where work is started", () => {
  it("says where the month stands, with a way to the Cost page, and nothing when it cannot be read", async () => {
    const first = open(<MonthCost workspaceId="w-1" />);
    const line = await screen.findByLabelText("Cost this month");
    expect(line).toHaveTextContent("3.78 USD spent this month, of a limit of 5.00 USD.");
    expect(within(line).getByRole("link", { name: "Cost" })).toHaveAttribute("href", "/w/w-1/settings/cost");
    first.unmount();

    answers[`GET ${URL}`] = answer(500, { error: { code: "error", message: "Something went wrong." } });
    const { container } = open(<MonthCost workspaceId="w-1" />);
    await new Promise((done) => setTimeout(done, 50));
    expect(container).toBeEmptyDOMElement();
  });
});
