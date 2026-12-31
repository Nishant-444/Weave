import { FormEvent, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

interface NewCollectionModalProps {
  onClose: () => void;
  onCreateCollection: (name: string) => Promise<void>;
}

export function NewCollectionModal({ onClose, onCreateCollection }: NewCollectionModalProps) {
  const [name, setName] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const nameInput = useRef<HTMLInputElement>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim() || isSubmitting) return;

    setIsSubmitting(true);
    setError(null);
    try {
      await onCreateCollection(name.trim());
      onClose();
    } catch (err: any) {
      setError(err.message || "The chat could not be created. Please try again.");
      setIsSubmitting(false);
    }
  };

  return (
    <Dialog
      title="New chat"
      description="Each chat has its own documents, which only you can see."
      onClose={onClose}
      initialFocus={nameInput}
      className="max-w-md"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="space-y-1.5">
          <label htmlFor="chat-name" className="text-sm font-medium">
            Chat name
          </label>
          <Input
            id="chat-name"
            ref={nameInput}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Financial reports 2024"
            maxLength={100}
            required
            aria-describedby={error ? "chat-name-error" : undefined}
            className="h-10 text-base sm:text-sm"
          />
          {error && (
            <p id="chat-name-error" role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
        </div>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={!name.trim() || isSubmitting} className="gap-1.5">
            {isSubmitting && <Loader2 aria-hidden className="h-4 w-4 animate-spin" />}
            Create chat
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
