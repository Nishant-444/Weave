import { SignInButton, SignUpButton } from "@clerk/react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";

interface SignUpPromptProps {
  message: string | null; // null when it is closed
  onClose: () => void;
}

/** Says why an account is needed. Clerk's own form cannot show a reason. */
export function SignUpPrompt({ message, onClose }: SignUpPromptProps) {
  if (!message) return null;

  return (
    <Dialog title={message} onClose={onClose} className="max-w-sm">
      <div className="flex flex-wrap gap-2" onClick={onClose}>
        <SignUpButton mode="modal">
          <Button>Sign up free</Button>
        </SignUpButton>
        <SignInButton mode="modal">
          <Button variant="outline">I have an account</Button>
        </SignInButton>
      </div>
    </Dialog>
  );
}
