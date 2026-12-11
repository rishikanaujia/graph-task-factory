"use client";

// A workspace's members: who they are and what each may do. An owner changes a
// role and removes a member; anyone may leave. A workspace always has an
// owner, and the API is what enforces that: a refusal is shown as it was said.
//
// Removing someone, and leaving, ask to be confirmed: neither is undone here.

import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type InvitationMade, type Member, type MemberList } from "@/api/client";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { SettingsNav } from "@/components/settings/SettingsNav";
import { ago } from "@/lib/connections";
import { roleMeans } from "@/lib/sections";
import { usePolled } from "@/lib/usePolled";

const ROLES = ["owner", "editor", "viewer"] as const;

function label(role: string): string {
  return role.length > 0 ? role[0]!.toUpperCase() + role.slice(1) : role;
}

export default function Members() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session, refresh } = useSession();
  const router = useRouter();
  const role = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId)?.role : undefined;
  const isOwner = role === "owner";
  const { state, reload } = usePolled<MemberList>(workspaceId, () => api.members(workspaceId), () => false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [removing, setRemoving] = useState("");
  const [email, setEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("viewer");
  const [made, setMade] = useState<InvitationMade | null>(null);
  const [copied, setCopied] = useState(false);

  if (state.status === "loading") return <Notice title="Loading" />;
  if (state.status === "failed") {
    return state.notFound ? <Notice title="Not found">There is no such workspace.</Notice> : <Notice title="The members could not be read">{state.message}</Notice>;
  }
  const members = state.value.members;
  const waiting = state.value.invitations;

  async function act(what: () => Promise<unknown>, then: () => void | Promise<void>) {
    setBusy(true);
    setProblem("");
    try {
      await what();
      await then();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
      // What was asked did not happen: the question is put away, and the list read again.
      setRemoving("");
      reload();
    } finally {
      setBusy(false);
    }
  }

  function changeRole(member: Member, to: string) {
    void act(
      () => api.setMemberRole(workspaceId, member.id, to),
      async () => {
        // A person who changed their own role may now see less: what they may do is read again.
        if (member.you) await refresh();
        reload();
      },
    );
  }

  function remove(member: Member) {
    void act(
      () => api.removeMember(workspaceId, member.id),
      async () => {
        setRemoving("");
        if (member.you) {
          // No longer a member: the workspace is gone from this person's list.
          await refresh();
          router.push("/");
          return;
        }
        reload();
      },
    );
  }

  return (
    <main className="content">
      <h1>Settings</h1>
      <SettingsNav workspaceId={workspaceId} current="members" isOwner={isOwner} />
      <h2>Members</h2>
      <p className="lead">
        The people of this workspace and what each may do. A workspace always has an owner.
      </p>
      {problem ? (
        <p role="alert" className="problem spaced">
          {problem}
        </p>
      ) : null}
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Person</th>
            <th scope="col">Role</th>
            <th scope="col">Joined</th>
            <th scope="col">
              <span className="visually-hidden">Remove or leave</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {members.map((member) => (
            <tr key={member.id}>
              <th scope="row">
                {member.name}
                {member.you ? <span className="mark">You</span> : null}
                <span className="muted small cell-sub">{member.email}</span>
              </th>
              <td>
                {isOwner ? (
                  <select
                    aria-label={`Role of ${member.name}`}
                    value={member.role}
                    disabled={busy}
                    onChange={(event) => changeRole(member, event.target.value)}
                  >
                    {ROLES.map((r) => (
                      <option key={r} value={r}>
                        {label(r)}
                      </option>
                    ))}
                  </select>
                ) : (
                  label(member.role)
                )}
              </td>
              <td>{ago(member.joined_at)}</td>
              <td>
                {removing === member.id ? (
                  <span className="actions">
                    <button type="button" className="danger" disabled={busy} onClick={() => remove(member)}>
                      {member.you ? "Leave this workspace" : `Remove ${member.name}`}
                    </button>
                    <button type="button" className="secondary" onClick={() => setRemoving("")}>
                      Cancel
                    </button>
                  </span>
                ) : isOwner || member.you ? (
                  <button
                    type="button"
                    className="secondary destructive small"
                    disabled={busy}
                    onClick={() => setRemoving(member.id)}
                  >
                    {member.you ? "Leave" : "Remove"}
                  </button>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {isOwner ? (
        <>
          <h2>Invite someone</h2>
          <p className="muted small">
            An invitation is a link for one email address. This application sends no mail: you send the link
            yourself. Only that address can accept it, and only once. It proves that the person was given the link,
            not that the address is theirs.
          </p>
          <form
            className="form"
            onSubmit={(event) => {
              event.preventDefault();
              setCopied(false);
              void act(
                async () => setMade(await api.invite(workspaceId, email, inviteRole)),
                () => {
                  setEmail("");
                  reload();
                },
              );
            }}
          >
            <div className="field-row">
              <label className="field">
                <span className="field-label">Email address</span>
                <input type="email" required value={email} onChange={(event) => setEmail(event.target.value)} />
              </label>
              <label className="field field-short">
                <span className="field-label">Role</span>
                <select value={inviteRole} onChange={(event) => setInviteRole(event.target.value)}>
                  {ROLES.map((r) => (
                    <option key={r} value={r}>
                      {label(r)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="actions">
              <button type="submit" className="primary" disabled={busy || !email.trim()}>
                Invite
              </button>
              {email.trim() ? null : <span className="why-not">Give the address of the person to invite.</span>}
            </div>
          </form>
          {made ? (
            <div className="result spaced" role="status">
              <p>
                <strong>The link for {made.email}.</strong> It is shown this once: copy it now and send it to them.
                It can be used until {new Date(made.expires_at).toLocaleDateString("en-GB", { dateStyle: "long" })}.
              </p>
              <label className="field">
                <span className="field-label">Invitation link</span>
                <input readOnly value={made.link} onFocus={(event) => event.target.select()} />
              </label>
              <div className="actions">
                <button
                  type="button"
                  className="secondary"
                  onClick={() => void navigator.clipboard.writeText(made.link).then(() => setCopied(true))}
                >
                  {copied ? "Copied" : "Copy link"}
                </button>
                <button type="button" className="secondary" onClick={() => setMade(null)}>
                  Done
                </button>
              </div>
            </div>
          ) : null}
          {waiting.length > 0 ? (
            <table className="table">
              <caption>Invitations waiting</caption>
              <thead>
                <tr>
                  <th scope="col">Address</th>
                  <th scope="col">Role</th>
                  <th scope="col">Invited</th>
                  <th scope="col">
                    <span className="visually-hidden">Withdraw</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {waiting.map((invitation) => (
                  <tr key={invitation.id}>
                    <th scope="row">{invitation.email}</th>
                    <td>{label(invitation.role)}</td>
                    <td>
                      {ago(invitation.created_at)}
                      {invitation.invited_by ? ` by ${invitation.invited_by}` : ""}
                      <span className="muted small cell-sub">
                        {invitation.ended
                          ? "Its time has passed: it can no longer be accepted"
                          : `Can be accepted until ${new Date(invitation.expires_at).toLocaleDateString("en-GB", { dateStyle: "long" })}`}
                      </span>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="secondary destructive small"
                        disabled={busy}
                        onClick={() =>
                          void act(
                            () => api.withdrawInvitation(workspaceId, invitation.id),
                            () => {
                              if (made?.id === invitation.id) setMade(null);
                              reload();
                            },
                          )
                        }
                      >
                        Withdraw
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
        </>
      ) : null}

      <h2>What each role may do</h2>
      <dl className="facts">
        {ROLES.map((r) => (
          <div key={r}>
            <dt>{label(r)}</dt>
            <dd>{roleMeans(r).replace(/^You can/, "Can").replace(/ here/g, "")}</dd>
          </div>
        ))}
      </dl>
      <p className="muted small spaced">
        A person who has forgotten their password is given a new one by whoever runs this installation: the
        application sends no mail, so it cannot do that safely itself.
      </p>
    </main>
  );
}
