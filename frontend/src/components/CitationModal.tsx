import { FileText, Table } from "lucide-react";
import { placeOf } from "@/components/AnswerText";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Citation } from "@/types";

interface CitationModalProps {
  citation: Citation;
  onClose: () => void;
  onOpenDocument?: () => void; // left out when the document is no longer in the chat
}

/** One source of an answer, or of a key number, whose id is 0. */
export function CitationModal({ citation, onClose, onOpenDocument }: CitationModalProps) {
  const isPdf = citation.type === "pdf";
  return (
    <Dialog
      title={citation.source_file}
      description={citation.id > 0 ? `Source ${citation.id}, ${placeOf(citation).toLowerCase()}` : placeOf(citation)}
      icon={isPdf ? <FileText className="h-4 w-4" /> : <Table className="h-4 w-4" />}
      onClose={onClose}
    >
      <div className="min-h-0 space-y-4 overflow-y-auto">
        {/* An answer's query only has its table's internal name here. A key number has its value. */}
        {(!citation.sql_query || citation.id === 0) && (
          <section className="space-y-1.5">
            <h3 className="text-sm font-medium">{isPdf ? "What the page says" : citation.type === "csv_row" ? "What the row says" : "Result"}</h3>
            <div
              tabIndex={0}
              className="max-h-60 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-background p-3 text-sm leading-relaxed"
            >
              {citation.snippet}
            </div>
          </section>
        )}
        {citation.sql_query && (
          <section className="space-y-1.5">
            <h3 className="text-sm font-medium">The query that calculated it</h3>
            <pre
              tabIndex={0}
              className="max-h-60 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-background p-3 font-mono text-xs leading-relaxed"
            >
              <code>{citation.sql_query}</code>
            </pre>
          </section>
        )}
      </div>
      {onOpenDocument && (
        <div className="flex justify-end">
          <Button variant="outline" onClick={onOpenDocument}>
            {isPdf ? "Open this page" : "Open the table"}
          </Button>
        </div>
      )}
    </Dialog>
  );
}
