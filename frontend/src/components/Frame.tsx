"use client";

// The application's frame (the design template's): a bar across the top with
// the product's name, the workspace and the account; a narrow rail of sections
// down the left; the page beside it.
//
// The template's search box and notifications are left out until there is
// something to search and something to be told.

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

function RailLink({ section, base, active, last }: { section: Section; base: string; active: boolean; last?: boolean }) {
  return (
    <Link
      href={`${base}/${section.slug}`}
      aria-label={section.label}
      title={section.label}
      aria-current={active ? "page" : undefined}
      className={`rail-link${last ? " rail-link-last" : ""}`}
    >
      <Icon path={section.icon} />
    </Link>
  );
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
        <Link href={base} className="brand" aria-current={active ? undefined : "page"}>
          <svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" strokeWidth="2">
            <path
              d="M9 6a3 3 0 11-6 0 3 3 0 016 0zM21 6a3 3 0 11-6 0 3 3 0 016 0zM9 18a3 3 0 11-6 0 3 3 0 016 0zM9 6h6M6 9v6M14 17.5l2.5 2.5 4.5-5"
              stroke="var(--accent)"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          <span>Graph Task Factory</span>
        </Link>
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
      </header>
      <div className="body">
        <nav className="rail" aria-label="Main">
          {SECTIONS.map((section) => (
            <RailLink key={section.slug} section={section} base={base} active={active === section.slug} />
          ))}
          <RailLink section={SETTINGS} base={base} active={active === SETTINGS.slug} last />
        </nav>
        <div className="page">{children}</div>
      </div>
    </div>
  );
}
