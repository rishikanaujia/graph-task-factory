// The sections of a workspace, in the order the frame lists them. Each says
// which roadmap slice brings it, so that a page not yet built says so plainly.

export type Section = {
  slug: string;
  label: string;
  /** What the section will hold, for its page until it is built. */
  about: string;
  /** The roadmap slice or phase that brings it. Absent once it is built. */
  arrives?: string;
  /** The inside of a 24 by 24 icon, drawn with strokes. */
  icon: string;
};

export const SECTIONS: readonly Section[] = [
  {
    slug: "connections",
    label: "Connections",
    about: "The databases this workspace reads: add one and test it.",
    icon: "M5 6c0-1.7 3.1-3 7-3s7 1.3 7 3-3.1 3-7 3-7-1.3-7-3zM5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6",
  },
  {
    slug: "graph",
    label: "Graph",
    about: "A database's tables, columns, stored values and joins, with the evidence for each join.",
    icon: "M8.5 6a2.5 2.5 0 11-5 0 2.5 2.5 0 015 0zM20.5 8a2.5 2.5 0 11-5 0 2.5 2.5 0 015 0zM11.5 18a2.5 2.5 0 11-5 0 2.5 2.5 0 015 0zM8.4 6.6l7.2 1M7 8.3l1.6 7.3M16.3 10l-5.6 6.2",
  },
  {
    slug: "runs",
    label: "Runs",
    about: "Generating tasks: each run's stages, the tasks it accepted and the ones it rejected, with reasons.",
    icon: "M21 12a9 9 0 11-18 0 9 9 0 0118 0zM10 8.5l5.5 3.5-5.5 3.5z",
  },
  {
    slug: "tasks",
    label: "Tasks",
    about: "Accepted tasks, each with its question, reference SQL, expected result and evidence, and their review.",
    icon: "M3 6l2 2 3-3.5M3 13l2 2 3-3.5M12 6h9M12 13h9M12 19h9M4 19h3",
  },
  {
    slug: "evaluations",
    label: "Evaluations",
    about: "Frozen versions of task sets given to solvers, and which tasks each solved.",
    icon: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  },
];

export const SETTINGS: Section = {
  slug: "settings",
  label: "Settings",
  about: "Personal-data rules, members and invitations, models, what a run starts with, and the audit log.",
  icon: "M4 7h10M18 7h2M4 17h2M10 17h10M18 7a2 2 0 11-4 0 2 2 0 014 0zM10 17a2 2 0 11-4 0 2 2 0 014 0z",
};

export function sectionBySlug(slug: string): Section | undefined {
  return [...SECTIONS, SETTINGS].find((s) => s.slug === slug);
}

const ROLE_MEANS: Record<string, string> = {
  owner: "You can see and change everything here, and manage its members and settings.",
  editor: "You can see everything here and change connections, runs and tasks.",
  viewer: "You can see everything here and change nothing.",
};

/** What a role allows, in a sentence. An unknown role is described as the least. */
export function roleMeans(role: string): string {
  return ROLE_MEANS[role] ?? ROLE_MEANS.viewer!;
}

/**
 * The section a page belongs to, from its path below the workspace. A connection's graph pages
 * belong to Graph and its runs to Runs, though they sit under the connection, so that the tab
 * the person is reading is the one shown as current. None on the workspace's home page.
 */
export function sectionOf(segments: readonly string[]): string | undefined {
  const [first, , third] = segments;
  if (first === "connections" && (third === "graph" || third === "runs")) return third;
  return first;
}
