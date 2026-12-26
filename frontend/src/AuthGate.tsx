import { ReactNode, useEffect, useLayoutEffect, useState } from "react";
import {
  ClerkFailed,
  ClerkLoading,
  ClerkProvider,
  Show,
  SignInButton,
  SignUpButton,
  UserButton,
  useAuth,
} from "@clerk/react";
import { Layers, Loader2 } from "lucide-react";
import { App } from "@/App";
import { Button } from "@/components/ui/button";
import { setGuestExpiredHandler, setTokenGetter } from "@/lib/api";
import { Claim, claimGuest, guestToken } from "@/lib/guest";

const PUBLISHABLE_KEY = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY;
const CLAIM_NOTICE_DELAY_MS = 3_000;

/** Shows the app to someone with an account, and the trial to everyone else. */
export function AuthGate() {
  if (PUBLISHABLE_KEY) {
    return (
      <ClerkProvider publishableKey={PUBLISHABLE_KEY} afterSignOutUrl="/">
        <ClerkLoading>
          <Welcome>
            <Loader2 aria-label="Loading" className="h-5 w-5 animate-spin text-muted-foreground" />
          </Welcome>
        </ClerkLoading>
        <ClerkFailed>
          <Welcome>
            <p role="alert" className="text-sm">
              Sign-in did not load. Check your connection, then reload the page.
            </p>
          </Welcome>
        </ClerkFailed>
        <Show when="signed-out">
          <VisitorApp />
        </Show>
        <Show when="signed-in">
          <SignedInApp />
        </Show>
      </ClerkProvider>
    );
  }
  if (import.meta.env.PROD) {
    return (
      <Welcome>
        <p role="alert" className="text-sm">
          Sign-in is not configured.
        </p>
      </Welcome>
    );
  }
  // Local use without Clerk: the backend's LOCAL_USER_ID decides who is asking
  return <App />;
}

function VisitorApp() {
  const [expiredTrials, setExpiredTrials] = useState(0);

  useLayoutEffect(() => {
    setGuestExpiredHandler(() => setExpiredTrials((count) => count + 1));
    return () => setGuestExpiredHandler(null);
  }, []);

  // The key starts a clean page after a trial has expired, with nothing of it on screen
  return (
    <App
      key={expiredTrials}
      isVisitor
      notice={expiredTrials > 0 ? "Your trial has expired and its file is no longer available." : null}
      account={
        <div className="flex items-center gap-2">
          <SignInButton mode="modal">
            <Button size="sm" variant="ghost" className="h-8 px-2 text-xs">
              Sign in
            </Button>
          </SignInButton>
          <SignUpButton mode="modal">
            <Button size="sm" className="h-8 text-xs">
              Sign up
            </Button>
          </SignUpButton>
        </div>
      }
    />
  );
}

function SignedInApp() {
  const { userId, getToken } = useAuth();
  // Undefined while the visitor's trial is being moved to this account, which must finish before the chats load
  const [claim, setClaim] = useState<Claim | null | undefined>(() => (guestToken() ? undefined : null));
  const [claimState, setClaimState] = useState<"moving" | "slow" | "failed" | "expired">("moving");
  const isMoving = claimState === "moving" || claimState === "slow";

  // A layout effect, so that it is set before the app's first request
  useLayoutEffect(() => {
    setTokenGetter((fresh) => getToken({ skipCache: fresh }));
    return () => setTokenGetter(null);
  }, [getToken]);

  useEffect(() => {
    if (claim !== undefined || !isMoving) return;
    let isCurrent = true;
    const timer = setTimeout(() => setClaimState("slow"), CLAIM_NOTICE_DELAY_MS);
    claimGuest()
      .then((moved) => {
        if (!isCurrent) return;
        if (moved === "expired") setClaimState("expired");
        else setClaim(moved);
      })
      .catch((e) => {
        console.error("Failed to move the trial to the account:", e);
        if (isCurrent) setClaimState("failed");
      })
      .finally(() => clearTimeout(timer));
    return () => {
      isCurrent = false;
      clearTimeout(timer);
    };
  }, [claim, isMoving]);

  if (claim === undefined && claimState === "expired") {
    return (
      <Welcome>
        <div className="flex flex-col items-center gap-3">
          <p role="alert" className="max-w-sm text-sm">
            You are signed in. Your trial had already expired, so its chat could not be moved to your account.
          </p>
          <Button size="sm" onClick={() => setClaim(null)}>
            Continue
          </Button>
        </div>
      </Welcome>
    );
  }

  if (claim === undefined && claimState === "failed") {
    return (
      <Welcome>
        <div className="flex flex-col items-center gap-3">
          <p role="alert" className="max-w-sm text-sm">
            Your trial chat could not be moved to your account yet. Try again before the trial's 24 hours end, or it
            will be deleted.
          </p>
          <div className="flex gap-2">
            <Button size="sm" onClick={() => setClaimState("moving")}>
              Try again
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setClaim(null)}>
              Continue without it
            </Button>
          </div>
        </div>
      </Welcome>
    );
  }
  if (claim === undefined) {
    return (
      <Welcome>
        <Loader2 aria-label="Loading" className="h-5 w-5 animate-spin text-muted-foreground" />
        {claimState === "slow" && (
          <p role="status" className="text-sm">
            Moving your trial chat to your account. The server may need about a minute to wake up.
          </p>
        )}
      </Welcome>
    );
  }
  // The key starts a clean page for a different user, with nothing of the previous one
  return <App key={userId} account={<UserButton />} claim={claim} />;
}

function Welcome({ children }: { children: ReactNode }) {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-3 bg-background p-6 text-center text-foreground">
      <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-primary text-primary-foreground shadow-sm">
        <Layers className="h-6 w-6" />
      </div>
      <h1 className="font-poppins text-2xl font-bold tracking-tight">Weave</h1>
      <p className="max-w-sm text-sm text-muted-foreground">
        Ask questions about your PDFs and CSVs, with sources you can check.
      </p>
      <div className="mt-3 flex min-h-9 items-center gap-2">{children}</div>
    </main>
  );
}
