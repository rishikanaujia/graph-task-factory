"use client";

// Everything inside a workspace. Nothing is shown until the API has said who
// is signed in and that they are a member; a workspace they are not in looks
// the same as one that does not exist, as it does to the API.

import Link from "next/link";
import { useParams, useRouter, useSelectedLayoutSegments } from "next/navigation";
import { useEffect } from "react";
import { Frame } from "@/components/Frame";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";
import { sectionOf } from "@/lib/sections";

export default function WorkspaceLayout({ children }: { children: React.ReactNode }) {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const section = sectionOf(useSelectedLayoutSegments());
  const { session, signOut } = useSession();
  const router = useRouter();

  useEffect(() => {
    if (session.status === "signed-out") router.replace("/sign-in");
  }, [session.status, router]);

  if (session.status === "failed") return <Notice title="The application could not be reached">{session.message}</Notice>;
  if (session.status !== "signed-in") return <Notice title="Loading" />;

  const workspace = session.me.workspaces.find((w) => w.id === workspaceId);
  if (!workspace) {
    return (
      <Notice title="Not found">
        There is no such workspace, or you are not a member of it.{" "}
        <Link className="link" href="/">
          Go to your workspace
        </Link>
      </Notice>
    );
  }
  return (
    <Frame
      account={session.me.user}
      workspaces={session.me.workspaces}
      workspace={workspace}
      active={section ?? undefined}
      onSwitch={(id) => router.push(`/w/${id}`)}
      onSignOut={() => void signOut()}
    >
      {children}
    </Frame>
  );
}
