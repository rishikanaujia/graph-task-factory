// The workspace's personal-data settings, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Settings from "@/app/w/[workspaceId]/settings/page";
import { SessionProvider } from "@/components/session";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useParams: () => ({ workspaceId: "w-1" }),
  useSelectedLayoutSegment: () => "settings",
}));

const URL = "/api/workspaces/w-1/settings/personal-data";
const USUAL = ["email", "phone", "ssn"];
const SETTINGS = {
  detect: true,
  name_words: USUAL,
  by_values: true,
  hide_names: false,
  join_keys: true,
  default_name_words: USUAL,
  connections: [],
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
      <Settings />
    </SessionProvider>,
  );
}

describe("the personal-data settings", () => {
  it("shows what the workspace has, and says what marking does and does not promise", async () => {
    open();
    expect(await screen.findByRole("heading", { name: "Personal data" })).toBeInTheDocument();
    expect(screen.getByLabelText("Detect personal data")).toBeChecked();
    expect(screen.getByLabelText("Words in a column's name that mark it")).toHaveValue("email\nphone\nssn");
    expect(screen.getByLabelText("Also examine values")).toBeChecked();
    expect(screen.getByLabelText("Keep marked columns' names from the model too")).not.toBeChecked();
    expect(screen.getByLabelText("A marked column may be a join key")).toBeChecked();
    expect(screen.getByText(/It is not a guarantee/)).toBeInTheDocument();
    expect(screen.getByText("There is no connection yet.")).toBeInTheDocument();
  });

  it("lets an owner change them, sends all five, and shows the words as the server kept them", async () => {
    answers[`PUT ${URL}`] = answer(200, { ...SETTINGS, name_words: ["email", "nickname"], by_values: false, hide_names: true, join_keys: false });
    open();
    const words = await screen.findByLabelText("Words in a column's name that mark it");
    await userEvent.clear(words);
    await userEvent.type(words, " Email, NICKNAME{enter}email ");
    await userEvent.click(screen.getByLabelText("Also examine values"));
    await userEvent.click(screen.getByLabelText("Keep marked columns' names from the model too"));
    await userEvent.click(screen.getByLabelText("A marked column may be a join key"));
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByRole("status")).toHaveTextContent("take effect at each connection's next build");
    expect(sent).toEqual([
      {
        method: "PUT",
        path: URL,
        body: { detect: true, name_words: ["Email", "NICKNAME", "email"], by_values: false, hide_names: true, join_keys: false },
      },
    ]);
    expect(words).toHaveValue("email\nnickname");
  });

  it("warns what switching detection off will expose, before it is saved", async () => {
    open();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    await userEvent.click(await screen.findByLabelText("Detect personal data"));
    expect(screen.getByRole("note")).toHaveTextContent("will be indexed, shown to members and sent to the model");
    expect(screen.getByRole("note")).toHaveTextContent("Columns a person marked stay marked.");
    expect(screen.getByLabelText("Words in a column's name that mark it")).toBeDisabled();
    expect(screen.getByLabelText("Also examine values")).toBeDisabled();
    expect(sent).toEqual([]);
  });

  it("puts the usual words back when asked", async () => {
    answers[`GET ${URL}`] = answer(200, { ...SETTINGS, name_words: ["nickname"] });
    open();
    const words = await screen.findByLabelText("Words in a column's name that mark it");
    expect(words).toHaveValue("nickname");
    await userEvent.click(screen.getByRole("button", { name: "Put the usual words back" }));
    expect(words).toHaveValue("email\nphone\nssn");
  });

  it("shows the API's reason when a word cannot be used, and keeps what was typed", async () => {
    answers[`PUT ${URL}`] = answer(422, {
      error: { code: "invalid_settings", message: "'e-mail' cannot be used: a word is 2 to 40 letters and digits, with no spaces or punctuation." },
    });
    open();
    const words = await screen.findByLabelText("Words in a column's name that mark it");
    await userEvent.clear(words);
    await userEvent.type(words, "e-mail");
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("'e-mail' cannot be used");
    expect(words).toHaveValue("e-mail");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it.each(["editor", "viewer"])("shows a %s the settings and lets them change nothing", async (role) => {
    as(role);
    open();
    expect(await screen.findByText("Only an owner of this workspace can change these.")).toBeInTheDocument();
    for (const box of screen.getAllByRole("checkbox")) expect(box).toBeDisabled();
    expect(screen.getByLabelText("Words in a column's name that mark it")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save settings" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Put the usual words back" })).not.toBeInTheDocument();
  });

  it("shows what each connection's graph marked, and nothing as zero where there is no graph", async () => {
    answers[`GET ${URL}`] = answer(200, {
      ...SETTINGS,
      connections: [
        { id: "c-1", name: "Warehouse", has_graph: true, by_name: 32, by_values: 1, by_person: 2, built_with_these: true },
        { id: "c-2", name: "Archive", has_graph: true, by_name: 5, by_values: 0, by_person: 0, built_with_these: false },
        { id: "c-3", name: "New", has_graph: false, by_name: null, by_values: null, by_person: null, built_with_these: null },
      ],
    });
    open();
    const rows = (await screen.findAllByRole("row")).slice(1);
    expect(within(rows[0]!).getAllByRole("cell").map((c) => c.textContent)).toEqual(["32", "1", "2", "Yes"]);
    expect(within(rows[0]!).getByRole("link", { name: "Warehouse" })).toHaveAttribute("href", "/w/w-1/connections/c-1");
    expect(rows[1]).toHaveTextContent("No: build again to apply them");
    expect(within(rows[2]!).getAllByRole("cell").map((c) => c.textContent)).toEqual(["No graph has been built"]);
  });

  it("says so when the settings cannot be read", async () => {
    answers[`GET ${URL}`] = answer(500, { error: { code: "internal_error", message: "Something went wrong on our side." } });
    open();
    await waitFor(() => expect(screen.getByRole("heading", { name: "The settings could not be read" })).toBeInTheDocument());
  });
});
