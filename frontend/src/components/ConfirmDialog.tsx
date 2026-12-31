import { useRef } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";

export interface Confirmation {
  title: string;
  message: string;
  action: string; // the label of the button that does it
  onConfirm: () => void;
}

/** Asks before something is deleted. The safe button has the focus. */
export function ConfirmDialog({ confirmation, onClose }: { confirmation: Confirmation; onClose: () => void }) {
  const cancel = useRef<HTMLButtonElement>(null);
  return (
    <Dialog
      title={confirmation.title}
      description={confirmation.message}
      onClose={onClose}
      initialFocus={cancel}
      className="max-w-md"
    >
      <div className="flex justify-end gap-2">
        <Button ref={cancel} variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button
          variant="destructive"
          onClick={() => {
            onClose();
            confirmation.onConfirm();
          }}
        >
          {confirmation.action}
        </Button>
      </div>
    </Dialog>
  );
}
