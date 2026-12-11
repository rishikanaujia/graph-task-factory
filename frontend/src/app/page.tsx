"use client";

// The front door: sends a signed-in person to their first workspace, and
// anyone else to sign in.

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { Notice } from "@/components/Notice";
import { useSession } from "@/components/session";

export default function Start() {
  const { session, signOut } = useSession();
  const router = useRouter();
  const first = session.status === "signed-in" ? session.me.workspaces[0]?.id : undefined;

  useEffect(() => {
    if (session.status === "signed-out") router.replace("/sign-in");
    else if (first) router.replace(`/w/${first}`);
  }, [session.status, first, router]);

  if (session.status === "failed") return <Notice title="The application could not be reached">{session.message}</Notice>;
  if (session.status === "signed-in" && !first) {
    return (
      <Notice title="You are not in a workspace yet">
        Ask the person who runs this installation to add {session.me.user.email} to one.{" "}
        <button type="button" className="link" onClick={() => void signOut()}>
          Sign out
        </button>
      </Notice>
    );
  }
  return <Notice title="Loading" />;
}
