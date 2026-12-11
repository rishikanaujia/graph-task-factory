"use client";

// Changing a connection. Only what was changed is sent.

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError, type Connection } from "@/api/client";
import { ConnectionForm } from "@/components/connections/ConnectionForm";
import { Notice } from "@/components/Notice";

export default function EditConnection() {
  const { workspaceId, connectionId } = useParams<{ workspaceId: string; connectionId: string }>();
  const router = useRouter();
  const base = `/w/${workspaceId}/connections`;
  const [found, setFound] = useState<Connection | null>(null);
  const [problem, setProblem] = useState<{ message: string; notFound: boolean } | null>(null);

  useEffect(() => {
    let current = true;
    api.connection(workspaceId, connectionId).then(
      (connection) => current && setFound(connection),
      (error: unknown) =>
        current &&
        setProblem({
          message: error instanceof Error ? error.message : "Something went wrong.",
          notFound: error instanceof ApiError && error.status === 404,
        }),
    );
    return () => {
      current = false;
    };
  }, [workspaceId, connectionId]);

  if (problem?.notFound) {
    return (
      <Notice title="Not found">
        There is no such connection.{" "}
        <Link className="link" href={base}>
          All connections
        </Link>
      </Notice>
    );
  }
  if (problem) return <Notice title="The connection could not be read">{problem.message}</Notice>;
  if (!found) return <Notice title="Loading" />;

  return (
    <main className="content">
      <h1>Change {found.name}</h1>
      <p className="lead">Anything but a new name tests the connection again as it then is.</p>
      <ConnectionForm
        existing={found}
        cancelTo={`${base}/${found.id}`}
        onSave={async (changes) => {
          if (Object.keys(changes).length > 0) await api.changeConnection(workspaceId, found.id, changes);
          router.push(`${base}/${found.id}`);
        }}
      />
    </main>
  );
}
