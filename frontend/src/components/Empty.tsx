// An empty list, said as a card: a sentence on why there is nothing here, and
// the one link that leads to its first item. Nothing is counted or invented.

import Link from "next/link";
import type { ReactNode } from "react";

export function Empty({
  children,
  action,
}: {
  children: ReactNode;
  /** The page that adds the first item, when the person may go there. */
  action?: { href: string; label: string };
}) {
  return (
    <div className="empty">
      <p>{children}</p>
      {action ? (
        <Link className="secondary" href={action.href}>
          {action.label}
        </Link>
      ) : null}
    </div>
  );
}
