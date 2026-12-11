// The members page, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Members from "@/app/w/[workspaceId]/settings/members/page";
import { SessionProvider } from "@/components/session";

const router = { replace: vi.fn(), push: vi.fn() };

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => ({ workspaceId: "w-1" }),
  useSelectedLayoutSegment: () => "settings",
}));

const URL = "/api/workspaces/w-1/members";
const ADA = { id: "u-1", name: "Ada", email: "ada@example.com", role: "owner", joined_at: "2026-12-01T10:00:00Z", you: true };
const BEN = { id: "u-2", name: "Ben", email: "ben@example.com", role: "editor", joined_at: "2026-12-02T10:00:00Z", you: false };
const CY = { id: "u-3", name: "<i>Cy</i>", email: "cy@example.com", role: "viewer", joined_at: "2026-12-03T10:00:00Z", you: false };

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer>;
let sent: { method: string; path: string; body?: Record<string, unknown> }[];
let meAsked: number;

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
  meAsked = 0;
  router.push.mockClear();
  answers = { [`GET ${URL}`]: answer(200, { members: [ADA, BEN, CY], invitations: [] }) };
  as("owner");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    if (path === "/api/me") meAsked += 1;
    if (method !== "GET") sent.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(found.status === 204 ? null : JSON.stringify(found.body), { status: found.status });
  });
});

function open() {
  return render(
    <SessionProvider>
      <Members />
    </SessionProvider>,
  );
}

describe("the members of a workspace", () => {
  it("lists each member with their role, marks the person reading, and shows a name as text", async () => {
    const { container } = open();
    const ada = (await screen.findByRole("rowheader", { name: /Ada/ })).closest("tr")!;
    expect(ada).toHaveTextContent("You");
    expect(ada).toHaveTextContent("ada@example.com");
    expect(within(ada).getByLabelText("Role of Ada")).toHaveValue("owner");
    expect(screen.getByRole("rowheader", { name: /<i>Cy<\/i>/ })).toBeInTheDocument();
    expect(container.querySelector("th i")).toBeNull();
    expect(screen.getByRole("link", { name: "Members" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Personal data" })).toHaveAttribute("href", "/w/w-1/settings");
    expect(screen.getByText(/whoever runs this installation/)).toBeInTheDocument();
  });

  it("lets an owner change a role", async () => {
    answers[`PUT ${URL}/u-2`] = answer(200, { members: [ADA, { ...BEN, role: "viewer" }, CY], invitations: [] });
    open();
    const role = await screen.findByLabelText("Role of Ben");
    answers[`GET ${URL}`] = answer(200, { members: [ADA, { ...BEN, role: "viewer" }, CY], invitations: [] });
    await userEvent.selectOptions(role, "viewer");
    await waitFor(() => expect(screen.getByLabelText("Role of Ben")).toHaveValue("viewer"));
    expect(sent).toEqual([{ method: "PUT", path: `${URL}/u-2`, body: { role: "viewer" } }]);
  });

  it("shows the refusal when the last owner would stop being one, and leaves the role as it was", async () => {
    answers[`PUT ${URL}/u-1`] = answer(409, {
      error: { code: "needs_an_owner", message: "A workspace needs an owner: make someone else an owner first." },
    });
    open();
    await userEvent.selectOptions(await screen.findByLabelText("Role of Ada"), "editor");
    expect(await screen.findByRole("alert")).toHaveTextContent("A workspace needs an owner");
    await waitFor(() => expect(screen.getByLabelText("Role of Ada")).toHaveValue("owner"));
  });

  it("shows the refusal when the only owner tries to leave, and puts the question away", async () => {
    answers[`DELETE ${URL}/u-1`] = answer(409, {
      error: { code: "needs_an_owner", message: "A workspace needs an owner: make someone else an owner first." },
    });
    open();
    const ada = (await screen.findByRole("rowheader", { name: /Ada/ })).closest("tr")!;
    await userEvent.click(within(ada).getByRole("button", { name: "Leave" }));
    await userEvent.click(within(ada).getByRole("button", { name: "Leave this workspace" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("A workspace needs an owner");
    expect(screen.queryByRole("button", { name: "Leave this workspace" })).not.toBeInTheDocument();
    expect(router.push).not.toHaveBeenCalled();
  });

  it("asks before removing a member, and removes only when confirmed", async () => {
    answers[`DELETE ${URL}/u-2`] = answer(204);
    open();
    const ben = (await screen.findByRole("rowheader", { name: /Ben/ })).closest("tr")!;
    await userEvent.click(within(ben).getByRole("button", { name: "Remove" }));
    expect(sent).toEqual([]);
    await userEvent.click(within(ben).getByRole("button", { name: "Cancel" }));
    await userEvent.click(within(ben).getByRole("button", { name: "Remove" }));
    answers[`GET ${URL}`] = answer(200, { members: [ADA, CY], invitations: [] });
    await userEvent.click(within(ben).getByRole("button", { name: "Remove Ben" }));
    await waitFor(() => expect(screen.queryByRole("rowheader", { name: /Ben/ })).not.toBeInTheDocument());
    expect(sent).toEqual([{ method: "DELETE", path: `${URL}/u-2`, body: undefined }]);
    expect(router.push).not.toHaveBeenCalled();
  });

  it("lets a member leave, reads again what they may see, and takes them away from the workspace", async () => {
    as("viewer");
    answers[`GET ${URL}`] = answer(200, { members: [BEN, { ...ADA, role: "viewer" }], invitations: [] });
    answers[`DELETE ${URL}/u-1`] = answer(204);
    open();
    const ada = (await screen.findByRole("rowheader", { name: /Ada/ })).closest("tr")!;
    // A viewer changes nobody's role and removes nobody else.
    expect(screen.queryByLabelText("Role of Ben")).not.toBeInTheDocument();
    expect(screen.getAllByRole("button")).toHaveLength(1);
    await userEvent.click(within(ada).getByRole("button", { name: "Leave" }));
    const asked = meAsked;
    await userEvent.click(within(ada).getByRole("button", { name: "Leave this workspace" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/"));
    expect(meAsked).toBeGreaterThan(asked);
    expect(sent).toEqual([{ method: "DELETE", path: `${URL}/u-1`, body: undefined }]);
  });
});
