// The frame of the pages a person sees before signing in: sign in, sign up,
// a forgotten password, and opening a link sent by email. What the product does
// on the left, the form on the right (slice R10).

import { BrandMark } from "@/components/Frame";
import { SignInStory } from "@/components/SignInStory";

export function AuthShell({ children }: { children: React.ReactNode }) {
  return (
    <main className="sign-in-split">
      <SignInStory />
      <section className="sign-in-side">
        <span className="brand">
          <BrandMark />
          <span>Graph Task Factory</span>
        </span>
        {children}
        <p className="muted small sign-in-foot">Models propose; execution decides.</p>
      </section>
    </main>
  );
}
