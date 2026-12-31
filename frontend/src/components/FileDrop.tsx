import { ChangeEvent, DragEvent, ReactNode, useRef, useState } from "react";
import { Loader2, UploadCloud } from "lucide-react";
import { cn } from "@/lib/utils";

interface FileDropProps {
  title: string;
  hint: ReactNode;
  onFiles: (files: File[]) => void;
  isBusy?: boolean;
  isDisabled?: boolean;
  multiple?: boolean;
  onBlocked?: () => void; // when set, no more files can be added, and this explains why
  className?: string;
}

/** A button that opens the file picker, and takes dropped files. */
export function FileDrop({ title, hint, onFiles, isBusy, isDisabled, multiple, onBlocked, className }: FileDropProps) {
  const [isDragOver, setIsDragOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const isOff = isBusy || isDisabled;

  const take = (list: FileList | null) => {
    const files = Array.from(list ?? []).slice(0, multiple ? undefined : 1);
    if (files.length === 0 || isOff) return;
    if (onBlocked) onBlocked();
    else onFiles(files);
  };

  const handleDrop = (e: DragEvent) => {
    e.preventDefault();
    setIsDragOver(false);
    take(e.dataTransfer.files);
  };

  const handleChange = (e: ChangeEvent<HTMLInputElement>) => {
    take(e.target.files);
    e.target.value = ""; // so that the same file can be chosen again
  };

  return (
    // The drop is handled outside the button, because a disabled button would let the browser open the file instead
    <div
      onDragOver={(e) => {
        e.preventDefault();
        if (!isOff) setIsDragOver(true);
      }}
      onDragLeave={() => setIsDragOver(false)}
      onDrop={handleDrop}
      className="w-full"
    >
      <button
        type="button"
        disabled={isOff}
        onClick={() => (onBlocked ? onBlocked() : input.current?.click())}
        className={cn(
          "flex w-full flex-col items-center gap-1 rounded-xl border-2 border-dashed border-input px-4 py-5 text-center transition-colors disabled:cursor-default",
          isDragOver ? "border-primary bg-primary/5" : "enabled:hover:border-primary/50 enabled:hover:bg-muted/50",
          className
        )}
      >
        {isBusy ? (
          <Loader2 aria-hidden className="mb-1 h-7 w-7 animate-spin text-muted-foreground" />
        ) : (
          <UploadCloud aria-hidden className="mb-1 h-7 w-7 text-muted-foreground" />
        )}
        <span className="text-sm font-medium">{isBusy ? "Working on it…" : title}</span>
        <span className="text-xs text-muted-foreground">{hint}</span>
      </button>
      <input
        ref={input}
        type="file"
        accept=".pdf,.csv"
        multiple={multiple}
        aria-label={title}
        className="hidden"
        onChange={handleChange}
      />
    </div>
  );
}
