// Inviting someone, and accepting an invitation, with the API replaced by fixed answers.

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import InvitationPage from "@/app/invitation/page";
import Members from "@/app/w/[workspaceId]/settings/members/page";
import { SessionProvider } from "@/components/session";

const router = { replace: vi.fn(), push: vi.fn() };

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useParams: () => ({ workspaceId: "w-1" }),
  useSelectedLayoutSegment: () => "settings",
}));

const MEMBERS = "/api/workspaces/w-1/members";
const INVITATIONS = "/api/workspaces/w-1/invitations";
const TOKEN = "t0ken-that-only-the-link-holds";
const ADA = { id: "u-1", name: "Ada", email: "ada@example.com", role: "owner", joined_at: "2026-12-01T10:00:00Z", you: true };
const WAITING = {
  id: "i-1",
  email: "nia@example.com",
  role: "editor",
  invited_by: "Ada",
  created_at: "2026-12-08T10:00:00Z",
  expires_at: "2026-12-15T10:00:00Z",
  ended: false,
};
const FOR = { workspace: "Analytics", email: "nia@example.com", role: "editor", expires_at: "2026-12-15T10:00:00Z", has_account: false };

type Answer = { status: number; body?: unknown };
let answers: Record<string, Answer>;
let sent: { method: string; path: string; body?: Record<string, unknown> }[];
let asked: string[];

function answer(status: number, body?: unknown): Answer {
  return { status, body };
}

function signedIn(email: string | null, role = "owner") {
  answers["GET /api/me"] = email
    ? answer(200, { user: { id: "u-1", email, name: "Ada" }, workspaces: [{ id: "w-1", name: "Analytics", role }] })
    : answer(401, { error: { code: "not_signed_in", message: "Sign in." } });
}

beforeEach(() => {
  sent = [];
  asked = [];
  router.replace.mockClear();
  answers = { [`GET ${MEMBERS}`]: answer(200, { members: [ADA], invitations: [] }) };
  signedIn("ada@example.com");
  window.history.replaceState(null, "", "/invitation");
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    asked.push(`${method} ${path}`);
    if (method !== "GET") sent.push({ method, path, body: init.body ? JSON.parse(init.body as string) : undefined });
    const found = answers[`${method} ${path}`];
    if (!found) throw new TypeError(`no answer set for ${method} ${path}`);
    return new Response(found.status === 204 ? null : JSON.stringify(found.body), { status: found.status });
  });
});

function open(page: React.ReactNode) {
  return render(<SessionProvider>{page}</SessionProvider>);
}

describe("inviting someone", () => {
  it("shows the link once, to copy, and says what an invitation is and is not", async () => {
    answers[`POST ${INVITATIONS}`] = answer(201, { ...WAITING, link: `http://localhost:3000/invitation#${TOKEN}` });
    open(<Members />);
    await userEvent.type(await screen.findByLabelText("Email address"), "nia@example.com");
    await userEvent.selectOptions(screen.getByLabelText("Role"), "editor");
    answers[`GET ${MEMBERS}`] = answer(200, { members: [ADA], invitations: [WAITING] });
    await userEvent.click(screen.getByRole("button", { name: "Invite" }));

    const shown = await screen.findByRole("status");
    expect(shown).toHaveTextContent("The link for nia@example.com. It is shown this once");
    expect(within(shown).getByLabelText("Invitation link")).toHaveValue(`http://localhost:3000/invitation#${TOKEN}`);
    expect(sent).toEqual([{ method: "POST", path: INVITATIONS, body: { email: "nia@example.com", role: "editor" } }]);
    expect(screen.getByText(/This application sends no mail/)).toBeInTheDocument();
    expect(screen.getByText(/not that the address is theirs/)).toBeInTheDocument();

    // The list of waiting invitations names the address and never has the link.
    const waiting = await screen.findByRole("table", { name: "Invitations waiting" });
    expect(waiting).toHaveTextContent("nia@example.com");
    expect(waiting).toHaveTextContent("by Ada");
    expect(waiting).not.toHaveTextContent(TOKEN);
    await userEvent.click(within(shown).getByRole("button", { name: "Done" }));
    expect(screen.queryByLabelText("Invitation link")).not.toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(TOKEN);
  });

  it("shows a refusal, withdraws an invitation, and says when one has ended", async () => {
    answers[`GET ${MEMBERS}`] = answer(200, { members: [ADA], invitations: [{ ...WAITING, ended: true }] });
    answers[`POST ${INVITATIONS}`] = answer(409, {
      error: { code: "already_a_member", message: "ada@example.com is already a member of this workspace." },
    });
    answers[`DELETE ${INVITATIONS}/i-1`] = answer(204);
    open(<Members />);
    expect(await screen.findByText(/Its time has passed/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Email address"), "ada@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Invite" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already a member");

    answers[`GET ${MEMBERS}`] = answer(200, { members: [ADA], invitations: [] });
    await userEvent.click(screen.getByRole("button", { name: "Withdraw" }));
    await waitFor(() => expect(screen.queryByRole("table", { name: "Invitations waiting" })).not.toBeInTheDocument());
    expect(sent.at(-1)).toEqual({ method: "DELETE", path: `${INVITATIONS}/i-1`, body: undefined });
  });

  it("offers nobody but an owner a way to invite", async () => {
    signedIn("ada@example.com", "editor");
    answers[`GET ${MEMBERS}`] = answer(200, { members: [{ ...ADA, role: "editor" }], invitations: [] });
    open(<Members />);
    expect(await screen.findByRole("rowheader", { name: /Ada/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Invite someone" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Invite" })).not.toBeInTheDocument();
  });
});

describe("accepting an invitation", () => {
  it("takes the token out of the address at once and sends it only in a body", async () => {
    signedIn(null);
    answers["POST /api/invitations/look"] = answer(200, FOR);
    window.history.replaceState(null, "", `/invitation#${TOKEN}`);
    open(<InvitationPage />);
    expect(await screen.findByRole("heading", { name: "Join Analytics" })).toBeInTheDocument();
    expect(window.location.hash).toBe("");
    expect(window.location.href).not.toContain(TOKEN);
    expect(asked.every((request) => !request.includes(TOKEN))).toBe(true);
    expect(sent).toEqual([{ method: "POST", path: "/api/invitations/look", body: { token: TOKEN } }]);
    expect(screen.getByText(/as an editor, as nia@example.com/)).toBeInTheDocument();
  });

  it("lets a person with no account choose a name and a password, and takes them to the workspace", async () => {
    signedIn(null);
    answers["POST /api/invitations/look"] = answer(200, FOR);
    answers["POST /api/invitations/accept"] = answer(200, { workspace_id: "w-1", workspace: "Analytics", role: "editor", user: { id: "u-9", email: "nia@example.com", name: "Nia" } });
    window.history.replaceState(null, "", `/invitation#${TOKEN}`);
    open(<InvitationPage />);
    await userEvent.type(await screen.findByLabelText("Your name"), "Nia");
    // The account's address is in the form, as what a password manager keeps the password under.
    const address = screen.getByLabelText("Email address");
    expect(address).toHaveValue(FOR.email);
    expect(address).toHaveAttribute("autocomplete", "username");
    expect(address).toHaveAttribute("readonly");
    await userEvent.type(screen.getByLabelText("Choose a password"), "a brand new long password");
    await userEvent.click(screen.getByRole("button", { name: "Join the workspace" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/w/w-1"));
    expect(sent.at(-1)).toEqual({
      method: "POST",
      path: "/api/invitations/accept",
      body: { token: TOKEN, name: "Nia", password: "a brand new long password" },
    });
  });

  it("has a person with an account sign in here as the invited address, then joins", async () => {
    signedIn(null);
    answers["POST /api/invitations/look"] = answer(200, { ...FOR, has_account: true });
    answers["POST /api/auth/sign-in"] = answer(200, { user: { id: "u-9", email: "nia@example.com", name: "Nia" } });
    answers["POST /api/invitations/accept"] = answer(200, { workspace_id: "w-1", workspace: "Analytics", role: "editor", user: { id: "u-9", email: "nia@example.com", name: "Nia" } });
    window.history.replaceState(null, "", `/invitation#${TOKEN}`);
    open(<InvitationPage />);
    expect(screen.queryByLabelText("Your name")).not.toBeInTheDocument();
    await userEvent.type(await screen.findByLabelText("Password for nia@example.com"), "her own password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in and join" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/w/w-1"));
    expect(sent.slice(1)).toEqual([
      { method: "POST", path: "/api/auth/sign-in", body: { email: "nia@example.com", password: "her own password" } },
      { method: "POST", path: "/api/invitations/accept", body: { token: TOKEN } },
    ]);
  });

  it("tells a person signed in as someone else that the invitation is not theirs, and offers no way to join", async () => {
    answers["POST /api/invitations/look"] = answer(200, FOR);
    window.history.replaceState(null, "", `/invitation#${TOKEN}`);
    open(<InvitationPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "You are signed in as ada@example.com. This invitation is for nia@example.com",
    );
    expect(screen.queryByRole("button", { name: /Join/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out, to accept as nia@example.com" })).toBeInTheDocument();
  });

  it("joins at once when signed in as the invited address", async () => {
    signedIn("nia@example.com", "viewer");
    answers["POST /api/invitations/look"] = answer(200, { ...FOR, has_account: true });
    answers["POST /api/invitations/accept"] = answer(200, { workspace_id: "w-2", workspace: "Analytics", role: "editor", user: { id: "u-9", email: "nia@example.com", name: "Nia" } });
    window.history.replaceState(null, "", `/invitation#${TOKEN}`);
    open(<InvitationPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Join the workspace" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/w/w-2"));
    expect(sent.at(-1)).toEqual({ method: "POST", path: "/api/invitations/accept", body: { token: TOKEN } });
  });

  it("says so when the invitation cannot be used, when there is none in the address, and when joining is refused", async () => {
    signedIn(null);
    answers["POST /api/invitations/look"] = answer(404, { error: { code: "invitation_unusable", message: "This invitation cannot be used. Ask for another." } });
    window.history.replaceState(null, "", `/invitation#${TOKEN}`);
    const first = open(<InvitationPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("This invitation cannot be used. Ask for another.");
    first.unmount();

    window.history.replaceState(null, "", "/invitation");
    const second = open(<InvitationPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("This address has no invitation in it.");
    second.unmount();

    answers["POST /api/invitations/look"] = answer(200, FOR);
    answers["POST /api/invitations/accept"] = answer(422, { error: { code: "invalid_account", message: "A password needs at least 12 characters." } });
    window.history.replaceState(null, "", `/invitation#${TOKEN}`);
    open(<InvitationPage />);
    await userEvent.type(await screen.findByLabelText("Your name"), "Nia");
    await userEvent.type(screen.getByLabelText("Choose a password"), "twelve chars");
    await userEvent.click(screen.getByRole("button", { name: "Join the workspace" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("A password needs at least 12 characters.");
    expect(screen.getByLabelText("Choose a password")).toHaveValue("");
    expect(router.replace).not.toHaveBeenCalled();
  });
});
