"use client";

// A workspace's home page: how many databases are connected, what the person's
// role allows, and each section, with the slice that brings those not built yet.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { useSession } from "@/components/session";
import { roleMeans, SECTIONS } from "@/lib/sections";

export default function Home() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const { session } = useSession();
  const workspace = session.status === "signed-in" ? session.me.workspaces.find((w) => w.id === workspaceId) : undefined;
  // null until the API has answered. A count that could not be read is not shown as zero.
  const [connected, setConnected] = useState<number | null>(null);
  const member = workspace !== undefined;
  useEffect(() => {
    if (!member) return;
    let current = true;
    api.connections(workspaceId).then(
      (found) => current && setConnected(found.length),
      () => current && setConnected(null),
    );
    return () => {
      current = false;
    };
  }, [workspaceId, member]);
  if (!workspace) return null;

  return (
    <main className="content">
      <h1>{workspace.name}</h1>
      <p className="lead">
        {connected === null ? "" : `${connectedSentence(connected)} `}
        {roleMeans(workspace.role)}
      </p>
      <ul className="cards">
        {SECTIONS.map((section) => (
          <li key={section.slug}>
            <Link href={`/w/${workspace.id}/${section.slug}`} className="card-link">
              <span className="card-title">{section.label}</span>
              <span className="card-about">{section.about}</span>
              {section.arrives ? <span className="card-when">Arrives with {section.arrives}</span> : null}
            </Link>
          </li>
        ))}
      </ul>
    </main>
  );
}

function connectedSentence(count: number): string {
  if (count === 0) return "No database is connected yet.";
  return count === 1 ? "One database is connected." : `${count} databases are connected.`;
}
