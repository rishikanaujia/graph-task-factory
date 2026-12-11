"use client";

// A section that is not built yet says so, and says which slice brings it.

import { useParams } from "next/navigation";
import { Notice } from "@/components/Notice";
import { sectionBySlug } from "@/lib/sections";

export default function SectionPage() {
  const { section: slug } = useParams<{ section: string }>();
  const section = sectionBySlug(slug);
  // A section that is built has pages of its own; this one is only for those that are not.
  if (!section || !section.arrives) return <Notice title="Not found">There is no such page.</Notice>;
  return (
    <main className="content">
      <h1>{section.label}</h1>
      <p className="lead">{section.about}</p>
      <p className="pending">Not built yet. It arrives with {section.arrives} of the roadmap.</p>
    </main>
  );
}
