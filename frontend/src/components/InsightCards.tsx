import React from "react";
import { FileText, Table } from "lucide-react";
import { Citation, Insight } from "@/types";

interface InsightCardsProps {
  insights: Insight[];
  onOpen: (citation: Citation) => void;
}

export const InsightCards: React.FC<InsightCardsProps> = ({ insights, onOpen }) => {
  if (insights.length === 0) return null;

  return (
    <section aria-label="Key metrics" className="flex shrink-0 gap-3 overflow-x-auto pb-1">
      {insights.map((insight, idx) => {
        const SourceIcon = insight.type === "pdf" ? FileText : Table;
        const source = insight.page_num
          ? `${insight.source_file} p.${insight.page_num}`
          : insight.source_file;
        return (
          <button
            key={`${insight.document_id}-${idx}`}
            type="button"
            title={`${insight.metric}: ${insight.value} (${source})`}
            onClick={() => onOpen({ ...insight, id: idx + 1 })}
            className="w-44 shrink-0 rounded-lg border border-border bg-card p-3 text-left shadow-sm transition-colors hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
          >
            <span className="block truncate text-xs text-muted-foreground">{insight.metric}</span>
            <span className="mt-0.5 block truncate font-poppins text-lg font-semibold text-foreground">
              {insight.value}
            </span>
            <span className="mt-1 flex items-center gap-1 text-[11px] text-muted-foreground">
              <SourceIcon className="h-3 w-3 shrink-0" />
              <span className="truncate">{source}</span>
            </span>
          </button>
        );
      })}
    </section>
  );
};
