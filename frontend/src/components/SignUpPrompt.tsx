import { SignInButton, SignUpButton } from "@clerk/react";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";

interface SignUpPromptProps {
  message: string | null; // null when it is closed
  onClose: () => void;
}

/** Says why an account is needed, over the chat, which stays readable. Clerk's own form cannot show a reason. */
export function SignUpPrompt({ message, onClose }: SignUpPromptProps) {
  if (!message) return null;

  return (
    <div className="fixed inset-x-0 bottom-0 z-40 p-4 sm:inset-0 sm:flex sm:items-center sm:justify-center sm:bg-black/40">
      <div
        role="dialog"
        aria-label="Sign up"
        className="relative w-full max-w-sm space-y-4 rounded-xl border border-border bg-card p-5 shadow-2xl"
      >
        <Button variant="ghost" size="icon" aria-label="Close" className="absolute right-2 top-2 h-8 w-8" onClick={onClose}>
          <X className="h-4 w-4" />
        </Button>
        <p className="pr-8 font-poppins text-sm font-semibold">{message}</p>
        <div className="flex gap-2" onClick={onClose}>
          <SignUpButton mode="modal">
            <Button size="sm">Sign up free</Button>
          </SignUpButton>
          <SignInButton mode="modal">
            <Button size="sm" variant="outline">
              I have an account
            </Button>
          </SignInButton>
        </div>
      </div>
    </div>
  );
}
