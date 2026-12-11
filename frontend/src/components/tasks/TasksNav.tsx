// The two pages of the Tasks section, as a row of links above each.

import Link from "next/link";

const PAGES = [
  { slug: "", label: "All tasks" },
  { slug: "sets", label: "Task sets" },
] as const;

export function TasksNav({ workspaceId, current }: { workspaceId: string; current: "" | "sets" }) {
  return (
    <nav className="subnav" aria-label="Tasks">
      {PAGES.map((page) => (
        <Link
          key={page.slug || "all"}
          href={`/w/${workspaceId}/tasks${page.slug ? `/${page.slug}` : ""}`}
          className={page.slug === current ? "subnav-link current" : "subnav-link"}
          aria-current={page.slug === current ? "page" : undefined}
        >
          {page.label}
        </Link>
      ))}
    </nav>
  );
}
