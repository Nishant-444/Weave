import { ReactNode, useLayoutEffect } from "react";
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
import { setTokenGetter } from "@/lib/api";

const PUBLISHABLE_KEY = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY;

/** Shows the app only to someone who may use it. */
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
          <Welcome>
            <SignInButton mode="modal">
              <Button>Sign in</Button>
            </SignInButton>
            <SignUpButton mode="modal">
              <Button variant="outline">Sign up</Button>
            </SignUpButton>
          </Welcome>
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

function SignedInApp() {
  const { userId, getToken } = useAuth();

  // A layout effect, so that it is set before the app's first request
  useLayoutEffect(() => {
    setTokenGetter((fresh) => getToken({ skipCache: fresh }));
    return () => setTokenGetter(null);
  }, [getToken]);

  // The key starts a clean page for a different user, with nothing of the previous one
  return <App key={userId} account={<UserButton />} />;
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
