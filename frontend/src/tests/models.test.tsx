// The Models page, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Models from "@/app/w/[workspaceId]/settings/models/page";
import { SessionProvider } from "@/components/session";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useParams: () => ({ workspaceId: "w-1" }),
  useSelectedLayoutSegment: () => "settings",
}));

const URL = "/api/workspaces/w-1/settings/models";
const ROLES = ["designer", "author", "solver", "describer"];
const OWN = ROLES.map((role) => ({ role, provider: "ollama", model: "small", local: true, chosen: false }));
const OFFERS = [
  { provider: "litellm", local: false, models: ["big", "bigger"], problem: "", reported_at: "2026-12-08T10:00:00Z" },
  { provider: "ollama", local: true, models: ["small", "smaller"], problem: "", reported_at: "2026-12-08T10:00:00Z" },
];
const SETTINGS = { roles: OWN, installation: OWN, offers: OFFERS, local_only: false };
const BIG_AUTHOR = OWN.map((r) => (r.role === "author" ? { ...r, provider: "litellm", model: "big", local: false, chosen: true } : r));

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
  answers = { [`GET ${URL}`]: answer(200, SETTINGS) };
  as("owner");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    if (method !== "GET") sent.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(JSON.stringify(found.body), { status: found.status });
  });
});

function open() {
  return render(
    <SessionProvider>
      <Models />
    </SessionProvider>,
  );
}

function row(role: string): HTMLElement {
  return screen.getByRole("rowheader", { name: new RegExp(`^${role}`) }).closest("tr")!;
}

describe("a workspace's models", () => {
  it("shows each role's model, where its prompts go, and what each provider offers", async () => {
    open();
    const author = await screen.findByLabelText("Model for the author");
    expect(author).toHaveValue("");
    expect(within(author).getByRole("option", { name: "The installation's: small" })).toBeInTheDocument();
    expect(within(author).getByRole("group", { name: "Model gateway" })).toBeInTheDocument();
    expect(within(author).getByRole("option", { name: "bigger" })).toBeInTheDocument();
    expect(row("Author")).toHaveTextContent("Stay on this installation");
    const gateway = screen.getByRole("rowheader", { name: /Model gateway/ }).closest("tr")!;
    expect(gateway).toHaveTextContent("Leave this installation");
    const offered = within(gateway).getByRole("list", { name: "Models Model gateway offers" });
    expect(within(offered).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["big", "bigger"]);
    expect(screen.getByLabelText("Keep everything on this installation")).not.toBeChecked();
    expect(screen.getByText(/the installation keeps where its providers are, and its key/)).toBeInTheDocument();
  });

  it("says where a role's prompts would go as soon as a model is chosen, and saves every role", async () => {
    answers[`PUT ${URL}`] = answer(200, { ...SETTINGS, roles: BIG_AUTHOR });
    open();
    await userEvent.selectOptions(await screen.findByLabelText("Model for the author"), "litellm\nbig");
    expect(row("Author")).toHaveTextContent("Sent to the model gateway");
    expect(row("Solver")).toHaveTextContent("Stay on this installation");
    await userEvent.click(screen.getByRole("button", { name: "Save models" }));
    expect(await screen.findByRole("status")).toHaveTextContent("a run under way keeps the models it was started with");
    expect(sent).toEqual([
      {
        method: "PUT",
        path: URL,
        body: {
          roles: { designer: null, author: { provider: "litellm", model: "big" }, solver: null, describer: null },
          local_only: false,
        },
      },
    ]);
    expect(screen.getByLabelText("Model for the author")).toHaveValue("litellm\nbig");
  });

  it("warns before saving that keeping everything local cannot hold with a gateway model, and shows the refusal", async () => {
    answers[`PUT ${URL}`] = answer(422, {
      error: { code: "invalid_models", message: "To keep everything on this installation, every role needs a local model. The author would use one that is not." },
    });
    open();
    await userEvent.selectOptions(await screen.findByLabelText("Model for the author"), "litellm\nbig");
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Keep everything on this installation"));
    expect(screen.getByRole("note")).toHaveTextContent("author would send prompts to the model gateway");
    await userEvent.click(screen.getByRole("button", { name: "Save models" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The author would use one that is not.");
    // The describer decides nothing: a gateway model for it breaks no rule.
    await userEvent.selectOptions(screen.getByLabelText("Model for the author"), "");
    await userEvent.selectOptions(screen.getByLabelText("Model for the describer"), "litellm\nbig");
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it("asks the runner to list the models again, and says it does so when it is free", async () => {
    answers[`POST ${URL}/refresh`] = answer(202, SETTINGS);
    open();
    await userEvent.click(await screen.findByRole("button", { name: "Refresh" }));
    expect(await screen.findByRole("status")).toHaveTextContent("The runner lists the models when it is free");
    expect(sent).toEqual([{ method: "POST", path: `${URL}/refresh`, body: undefined }]);
  });

  it("says why a provider's models are not known, and keeps showing a choice that is no longer offered", async () => {
    const silent = { ...OFFERS[0]!, models: [], problem: "The model gateway did not answer in time." };
    answers[`GET ${URL}`] = answer(200, { ...SETTINGS, roles: BIG_AUTHOR, offers: [silent, OFFERS[1]] });
    open();
    const author = await screen.findByLabelText("Model for the author");
    expect(author).toHaveValue("litellm\nbig");
    expect(within(author).getByRole("option", { name: "big (no longer offered)" })).toBeInTheDocument();
    expect(within(author).queryByRole("group", { name: "Model gateway" })).not.toBeInTheDocument();
    expect(screen.getByText("The model gateway did not answer in time.")).toBeInTheDocument();
    // A provider not listed is not taken as local.
    expect(row("Author")).toHaveTextContent("Sent to the model gateway");
  });

  it("says so when no runner has reported, and gives anyone but an owner the models to read and nothing to change", async () => {
    answers[`GET ${URL}`] = answer(200, { roles: [], installation: [], offers: [], local_only: false });
    const first = open();
    expect(await screen.findByText(/No service that generates tasks has started/)).toBeInTheDocument();
    expect(row("Author")).toHaveTextContent("Not known");
    first.unmount();

    as("viewer");
    answers[`GET ${URL}`] = answer(200, { ...SETTINGS, roles: BIG_AUTHOR });
    open();
    await waitFor(() => expect(row("Author")).toHaveTextContent("big"));
    expect(screen.queryByLabelText("Model for the author")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save models" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Refresh" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Keep everything on this installation")).toBeDisabled();
    expect(screen.getByText("Only an owner of this workspace changes these.")).toBeInTheDocument();
  });
});
