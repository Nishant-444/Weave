import { AlertCircle, CheckCircle2, Loader2 } from "lucide-react";
import { FileDrop } from "@/components/FileDrop";
import { JobProgressEvent } from "@/types";

interface IngestionZoneProps {
  onUploadFiles: (files: File[]) => void;
  activeJob: JobProgressEvent | null;
  isUploading: boolean;
  onBlocked?: () => void; // when set, no more files can be uploaded, and this explains why
}

const STAGES: Record<JobProgressEvent["stage"], string> = {
  queued: "Waiting to start",
  parsing: "Reading the file",
  chunking: "Splitting it into passages",
  embedding: "Making it searchable",
  storing: "Saving",
  extracting_insights: "Finding key numbers",
  done: "Ready. Ask about it in the chat.",
  failed: "This file could not be processed",
};

/** Adds files to the chat on screen, and shows how far the current one is. */
export function IngestionZone({ onUploadFiles, activeJob, isUploading, onBlocked }: IngestionZoneProps) {
  return (
    <section aria-label="Add files" className="shrink-0 space-y-3">
      <FileDrop
        title="Add a PDF or CSV"
        hint="Choose files, or drop them here"
        onFiles={onUploadFiles}
        isBusy={isUploading}
        multiple
        onBlocked={onBlocked}
        className="bg-card"
      />

      {activeJob && (
        <div role="status" className="space-y-2 rounded-lg border border-border bg-card p-3">
          <div className="flex items-center gap-2 text-sm">
            {activeJob.stage === "done" ? (
              <CheckCircle2 aria-hidden className="h-4 w-4 shrink-0 text-emerald-700" />
            ) : activeJob.stage === "failed" ? (
              <AlertCircle aria-hidden className="h-4 w-4 shrink-0 text-destructive" />
            ) : (
              <Loader2 aria-hidden className="h-4 w-4 shrink-0 animate-spin" />
            )}
            <span className="flex-1 font-medium">{STAGES[activeJob.stage] ?? "Processing"}</span>
            {activeJob.stage !== "done" && activeJob.stage !== "failed" && (
              <span className="tabular-nums text-muted-foreground">{activeJob.progress_percent}%</span>
            )}
          </div>
          {activeJob.stage === "failed" ? (
            <p className="text-sm text-muted-foreground">{activeJob.error || activeJob.message}</p>
          ) : (
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-secondary">
              <div
                className={`h-full w-full origin-left transition-transform duration-300 ${
                  activeJob.stage === "done" ? "bg-emerald-700" : "bg-primary"
                }`}
                style={{ transform: `scaleX(${activeJob.progress_percent / 100})` }}
              />
            </div>
          )}
        </div>
      )}
    </section>
  );
}
