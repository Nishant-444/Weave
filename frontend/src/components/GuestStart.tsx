import { ChangeEvent, DragEvent, useRef, useState } from "react";
import { Loader2, UploadCloud } from "lucide-react";
import { GUEST_UPLOAD_MB } from "@/lib/guest";

interface GuestStartProps {
  notice: string | null; // why an earlier trial is gone
  error: string | null;
  isBusy: boolean;
  isReady: boolean; // the server is awake
  onUploadFile: (file: File) => void;
  onOpenSample: () => void;
}

/** The first view for visitors: try Weave on one file, or on the sample. */
export function GuestStart({ notice, error, isBusy, isReady, onUploadFile, onOpenSample }: GuestStartProps) {
  const [isDragOver, setIsDragOver] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const isDisabled = isBusy || !isReady;

  const handleDrop = (e: DragEvent) => {
    e.preventDefault();
    setIsDragOver(false);
    const file = e.dataTransfer.files[0];
    if (file && !isDisabled) onUploadFile(file);
  };

  const handleChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = ""; // so that the same file can be chosen again
    if (file) onUploadFile(file);
  };

  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-4 overflow-y-auto p-4 text-center">
      {notice && (
        <p role="status" className="max-w-md rounded-lg border border-border bg-muted px-3 py-2 text-xs">
          {notice}
        </p>
      )}
      <div>
        <h1 className="font-poppins text-2xl font-bold tracking-tight">Try Weave: no account needed</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Ask questions about your PDFs and CSVs, with sources you can check.
        </p>
      </div>

      <button
        type="button"
        disabled={isDisabled}
        onClick={() => fileInput.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragOver(true);
        }}
        onDragLeave={() => setIsDragOver(false)}
        onDrop={handleDrop}
        className={`flex w-full max-w-md flex-col items-center gap-1 rounded-xl border-2 border-dashed px-4 py-10 transition-colors disabled:cursor-default disabled:opacity-60 ${
          isDragOver ? "border-primary bg-primary/5" : "border-border hover:border-primary/50 hover:bg-muted/30"
        }`}
      >
        {isBusy ? (
          <Loader2 aria-label="Loading" className="mb-1 h-8 w-8 animate-spin text-muted-foreground" />
        ) : (
          <UploadCloud className="mb-1 h-8 w-8 text-muted-foreground" />
        )}
        <span className="text-sm font-medium">Drop one PDF or CSV (up to {GUEST_UPLOAD_MB} MB)</span>
        <span className="text-xs text-muted-foreground">
          Expires after 24 hours, then deleted. Text is sent to our AI providers.
        </span>
      </button>
      <input ref={fileInput} type="file" accept=".pdf,.csv" className="hidden" onChange={handleChange} />

      {error && (
        <p role="alert" className="max-w-md text-sm text-destructive">
          {error}
        </p>
      )}

      <p className="text-sm text-muted-foreground">
        No file handy?{" "}
        <button
          type="button"
          disabled={isDisabled}
          onClick={onOpenSample}
          className="font-medium text-foreground underline underline-offset-2 disabled:opacity-60"
        >
          Use our sample
        </button>
      </p>
    </main>
  );
}
