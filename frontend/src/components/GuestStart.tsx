import { FileDrop } from "@/components/FileDrop";
import { Button } from "@/components/ui/button";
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
  const isDisabled = isBusy || !isReady;

  return (
    <main className="flex flex-1 flex-col overflow-y-auto p-4">
      <div className="m-auto flex w-full max-w-md flex-col items-center gap-5 py-6 text-center">
        {notice && (
          <p role="status" className="rounded-lg border border-border bg-muted px-3 py-2 text-sm">
            {notice}
          </p>
        )}
        <div>
          <h1 className="text-balance font-poppins text-2xl font-bold tracking-tight sm:text-3xl">
            Ask your PDFs and CSVs anything
          </h1>
          <p className="mt-2 text-pretty text-muted-foreground">
            Check each answer against the page or calculation it came from. No account needed to try it.
          </p>
        </div>

        <FileDrop
          title={`Choose or drop a PDF or CSV, up to ${GUEST_UPLOAD_MB} MB`}
          hint="Deleted after 24 hours. Its text is sent to our AI providers."
          onFiles={([file]) => onUploadFile(file)}
          isBusy={isBusy}
          isDisabled={!isReady}
          className="bg-card py-9"
        />

        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}

        <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-2 text-sm text-muted-foreground">
          No file handy?
          <Button variant="outline" disabled={isDisabled} onClick={onOpenSample}>
            Try it with our sample
          </Button>
        </div>
      </div>
    </main>
  );
}
