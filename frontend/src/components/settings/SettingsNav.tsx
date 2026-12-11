// The pages of a workspace's settings, as a row of links above each of them.

import Link from "next/link";

const PAGES = [
  { slug: "", label: "Personal data", owners: false },
  { slug: "members", label: "Members", owners: false },
  { slug: "models", label: "Models", owners: false },
  { slug: "run-defaults", label: "Run defaults", owners: false },
  { slug: "cost", label: "Cost", owners: false },
  // The log names every member and what each did: only an owner is offered it, and only an owner is answered.
  { slug: "audit", label: "Audit log", owners: true },
] as const;

type Props = { workspaceId: string; current: string; isOwner: boolean };

export function SettingsNav({ workspaceId, current, isOwner }: Props) {
  return (
    <nav className="subnav" aria-label="Settings">
      {PAGES.filter((page) => isOwner || !page.owners).map((page) => (
        <Link
          key={page.slug || "personal-data"}
          href={`/w/${workspaceId}/settings${page.slug ? `/${page.slug}` : ""}`}
          className={page.slug === current ? "subnav-link current" : "subnav-link"}
          aria-current={page.slug === current ? "page" : undefined}
        >
          {page.label}
        </Link>
      ))}
    </nav>
  );
}
