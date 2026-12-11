"use client";

// Adding a connection. Saving starts its first test, and the next page shows it.

import { useParams, useRouter } from "next/navigation";
import { api } from "@/api/client";
import { ConnectionForm } from "@/components/connections/ConnectionForm";

export default function NewConnection() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const router = useRouter();
  const base = `/w/${workspaceId}/connections`;
  return (
    <main className="content">
      <h1>Add a connection</h1>
      <p className="lead">
        A database this workspace will read. It is tested as soon as it is saved, and saved whether or not the
        test passes, so that a wrong port can be corrected without typing everything again.
      </p>
      <ConnectionForm
        cancelTo={base}
        onSave={async (fields) => {
          const added = await api.addConnection(workspaceId, fields);
          router.push(`${base}/${added.id}`);
        }}
      />
    </main>
  );
}
