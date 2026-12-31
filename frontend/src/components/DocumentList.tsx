import { FileText, Loader2, Table, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DocumentItem } from "@/types";
import { count } from "@/lib/utils";

interface DocumentListProps {
  documents: DocumentItem[] | null; // null while they load
  onInspectDoc: (doc: DocumentItem) => void;
  onDeleteDoc: (doc: DocumentItem) => void;
  canEdit: boolean;
}

const formatFileSize = (bytes: number) => {
  if (!bytes) return "0 B";
  const sizes = ["B", "KB", "MB", "GB"];
  const i = Math.floor(Math.log(bytes) / Math.log(1024));
  return `${parseFloat((bytes / 1024 ** i).toFixed(1))} ${sizes[i]}`;
};

export function DocumentList({ documents, onInspectDoc, onDeleteDoc, canEdit }: DocumentListProps) {
  return (
    <section aria-labelledby="documents-heading" className="rounded-xl border border-border bg-card p-2 lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
      <div className="px-2 pb-2 pt-1.5">
        <h2 id="documents-heading" className="font-poppins text-sm font-semibold">
          Documents{documents && documents.length > 0 && ` (${documents.length})`}
        </h2>
        <p className="text-xs text-muted-foreground">Answers in this chat use only these.</p>
      </div>

      {!documents ? (
        <div role="status" aria-label="Loading documents" className="space-y-2 p-2">
          <div className="h-9 animate-pulse rounded-md bg-muted" />
          <div className="h-9 animate-pulse rounded-md bg-muted" />
        </div>
      ) : documents.length === 0 ? (
        <p className="px-2 py-6 text-center text-sm text-muted-foreground">No documents yet.</p>
      ) : (
        <ul>
          {documents.map((doc) => {
            const Icon = doc.type === "pdf" ? FileText : Table;
            const details = (
              <>
                <Icon aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium" title={doc.filename}>
                    {doc.filename}
                  </span>
                  {doc.status === "processing" ? (
                    <span role="status" className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <Loader2 aria-hidden className="h-3 w-3 animate-spin" />
                      Getting it ready…
                    </span>
                  ) : doc.status === "failed" ? (
                    <span className="block text-xs text-destructive">{doc.error || "This file could not be processed."}</span>
                  ) : (
                    <span className="block text-xs text-muted-foreground">
                      {count(doc.total_pages, doc.type === "pdf" ? "page" : "row")}, {formatFileSize(doc.file_size)}
                    </span>
                  )}
                </span>
              </>
            );
            return (
              <li key={doc.id} className="flex items-center gap-1">
                {doc.status === "completed" ? (
                  <button
                    type="button"
                    onClick={() => onInspectDoc(doc)}
                    aria-label={`Open ${doc.filename}`}
                    className="flex min-h-11 min-w-0 flex-1 items-start gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-muted focus-visible:-outline-offset-2"
                  >
                    {details}
                  </button>
                ) : (
                  <div className="flex min-h-11 min-w-0 flex-1 items-start gap-2.5 px-2 py-1.5">{details}</div>
                )}
                {canEdit && (
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`Delete ${doc.filename}`}
                    title="Delete"
                    className="h-11 w-11 shrink-0 text-muted-foreground hover:text-destructive lg:h-9 lg:w-9"
                    onClick={() => onDeleteDoc(doc)}
                  >
                    <Trash2 className="h-4 w-4" />
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
