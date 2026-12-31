import { FileText, Table } from "lucide-react";
import { Citation, Insight } from "@/types";

interface InsightCardsProps {
  insights: Insight[];
  onOpen: (citation: Citation) => void;
}

export function InsightCards({ insights, onOpen }: InsightCardsProps) {
  if (insights.length === 0) return null;

  return (
    <section aria-label="Key numbers" className="-m-1 flex shrink-0 gap-2 overflow-x-auto p-1">
      {insights.map((insight, idx) => {
        const SourceIcon = insight.type === "pdf" ? FileText : Table;
        const source = insight.page_num ? `${insight.source_file}, page ${insight.page_num}` : insight.source_file;
        return (
          <button
            key={`${insight.document_id}-${idx}`}
            type="button"
            title={`${insight.metric}: ${insight.value} (${source})`}
            onClick={() => onOpen({ ...insight, id: 0 })}
            className="w-40 shrink-0 rounded-lg border border-border bg-card px-3 py-2 text-left transition-colors hover:bg-muted sm:w-44"
          >
            <span className="block truncate text-xs text-muted-foreground">{insight.metric}</span>
            <span className="block truncate font-poppins text-base font-semibold tabular-nums">{insight.value}</span>
            <span className="flex items-center gap-1 text-xs text-muted-foreground">
              <SourceIcon aria-hidden className="h-3 w-3 shrink-0" />
              <span className="truncate">{source}</span>
            </span>
          </button>
        );
      })}
    </section>
  );
}
