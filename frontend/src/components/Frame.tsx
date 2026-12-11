"use client";

// The application's frame (slice R10): a bar across the top with the product's
// mark and name, the sections by name, the workspace with the person's role in
// it, and the account; the page under it, in a centred column; a footer.
//
// A search box and notifications are left out until there is something to
// search and something to be told.

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import type { Account, WorkspaceSummary } from "@/api/client";
import { SECTIONS, SETTINGS, type Section } from "@/lib/sections";

function Icon({ path, size = 20 }: { path: string; size?: number }) {
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={path} />
    </svg>
  );
}

function initials(account: Account): string {
  const words = (account.name || account.email).trim().split(/\s+/);
  const letters = words.length > 1 ? words[0]![0]! + words[words.length - 1]![0]! : words[0]!.slice(0, 2);
  return letters.toUpperCase();
}

function Tab({ section, base, active }: { section: Section; base: string; active: boolean }) {
  return (
    <Link
      href={`${base}/${section.slug}`}
      aria-label={section.label}
      aria-current={active ? "page" : undefined}
      className="tab"
    >
      <Icon path={section.icon} size={16} />
      <span>{section.label}</span>
    </Link>
  );
}

/** The product's mark: its graph-and-tick drawing, white on a coloured tile. */
export function BrandMark() {
  return (
    <span className="brand-mark" aria-hidden="true">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#ffffff" strokeWidth="2.2">
        <path
          d="M9 6a3 3 0 11-6 0 3 3 0 016 0zM21 6a3 3 0 11-6 0 3 3 0 016 0zM9 18a3 3 0 11-6 0 3 3 0 016 0zM9 6h6M6 9v6M14 17.5l2.5 2.5 4.5-5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  );
}

/** A role as a word with a capital, for the badge beside the workspace. */
function roleLabel(role: string): string {
  return role ? role[0]!.toUpperCase() + role.slice(1) : role;
}

type Props = {
  account: Account;
  workspaces: readonly WorkspaceSummary[];
  workspace: WorkspaceSummary;
  /** The slug of the section being shown; none on the workspace's home page. */
  active?: string;
  onSwitch: (workspaceId: string) => void;
  onSignOut: () => void;
  children: React.ReactNode;
};

export function Frame({ account, workspaces, workspace, active, onSwitch, onSignOut, children }: Props) {
  const base = `/w/${workspace.id}`;
  const [open, setOpen] = useState(false);
  const menu = useRef<HTMLDivElement>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent ? event.key === "Escape" : !menu.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  return (
    <div className="frame">
      <header className="bar">
        <div className="bar-inner">
          <Link href={base} className="brand" aria-current={active ? undefined : "page"}>
            <BrandMark />
            <span>Graph Task Factory</span>
          </Link>
          <nav className="tabs" aria-label="Main">
            {[...SECTIONS, SETTINGS].map((section) => (
              <Tab key={section.slug} section={section} base={base} active={active === section.slug} />
            ))}
          </nav>
          <div className="bar-end">
            {workspaces.length > 1 ? (
              <select
                className="workspace"
                aria-label="Workspace"
                value={workspace.id}
                onChange={(event) => onSwitch(event.target.value)}
              >
                {workspaces.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name}
                  </option>
                ))}
              </select>
            ) : (
              <span className="workspace workspace-only">{workspace.name}</span>
            )}
            <span className="role" title="Your role in this workspace">
              {roleLabel(workspace.role)}
            </span>
            <div className="account" ref={menu}>
              <button
                type="button"
                className="avatar"
                aria-label="Account"
                aria-haspopup="true"
                aria-expanded={open}
                aria-controls={menuId}
                onClick={() => setOpen((was) => !was)}
              >
                {initials(account)}
              </button>
              {open ? (
                <div id={menuId} className="menu">
                  <p className="menu-name">{account.name}</p>
                  <p className="menu-email">{account.email}</p>
                  <p className="menu-role">
                    Your role here: <strong>{workspace.role}</strong>
                  </p>
                  <button type="button" className="menu-action" onClick={onSignOut}>
                    Sign out
                  </button>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      </header>
      <div className="page">{children}</div>
      <footer className="footer">
        <div className="footer-inner">
          <span>Graph Task Factory · validated question-and-SQL tasks from your database</span>
          <span>Models propose; execution decides.</span>
        </div>
      </footer>
    </div>
  );
}
