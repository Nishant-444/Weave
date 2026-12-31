import React, { memo, useMemo } from "react";
import ReactMarkdown, { Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Citation } from "@/types";

/** Where a source is, in words: "Page 3", "Row 12", or the whole table. */
export function placeOf({ type, page_num }: Pick<Citation, "type" | "page_num">): string {
  if (type === "sql_query") return "Whole table";
  const place = type === "pdf" ? "Page" : "Row";
  return page_num ? `${place} ${page_num}` : `${place} unknown`;
}

/** Turn [1] and [2], or 【4†...】, into buttons that open the source. */
function withCitations(text: string, citations: Citation[], onOpen: (citation: Citation) => void): React.ReactNode {
  // Normalize any internal grounding markers like 【4†L1-L4】 into clean [4],
  // and split grouped citations like [1, 3] into [1][3]
  const normalized = text
    .replace(/【(\d+)[^】]*】/g, "[$1]")
    .replace(/\[(\d+(?:\s*,\s*\d+)+)\]/g, (_, ids: string) =>
      ids.split(",").map((id) => `[${id.trim()}]`).join("")
    );

  return normalized.split(/(\[\d+\])/g).map((part, idx) => {
    const id = part.match(/^\[(\d+)\]$/)?.[1];
    const citation = id && citations.find((c) => c.id === Number(id));
    if (!citation) return part;
    const label = `Source ${citation.id}: ${citation.source_file}, ${placeOf(citation)}`;
    return (
      <button
        key={idx}
        type="button"
        onClick={() => onOpen(citation)}
        aria-label={label}
        title={label}
        className="mx-0.5 inline-flex min-h-6 min-w-6 items-center justify-center rounded border border-border bg-secondary px-1 align-baseline text-xs font-semibold tabular-nums text-foreground transition-colors hover:bg-primary hover:text-primary-foreground"
      >
        {citation.id}
      </button>
    );
  });
}

interface AnswerTextProps {
  content: string;
  citations?: Citation[];
  onOpenCitation: (citation: Citation) => void;
}

/** An answer, with its sources as buttons. Kept between renders, so that typing does not lose a text selection. */
export const AnswerText = memo(function AnswerText({ content, citations, onOpenCitation }: AnswerTextProps) {
  const components = useMemo<Components>(() => {
    const cite = (children: React.ReactNode) =>
      React.Children.map(children, (child) =>
        typeof child === "string" ? withCitations(child, citations ?? [], onOpenCitation) : child
      );
    return {
      p: ({ children }) => <p className="mb-2.5 last:mb-0">{cite(children)}</p>,
      strong: ({ children }) => <strong className="font-semibold">{cite(children)}</strong>,
      em: ({ children }) => <em>{cite(children)}</em>,
      li: ({ children }) => <li>{cite(children)}</li>,
      ul: ({ children }) => <ul className="my-2 list-disc space-y-1.5 pl-5">{children}</ul>,
      ol: ({ children }) => <ol className="my-2 list-decimal space-y-1.5 pl-5">{children}</ol>,
      h1: ({ children }) => <h3 className="mb-1 mt-3 font-poppins text-base font-semibold first:mt-0">{cite(children)}</h3>,
      h2: ({ children }) => <h3 className="mb-1 mt-3 font-poppins text-base font-semibold first:mt-0">{cite(children)}</h3>,
      h3: ({ children }) => <h4 className="mb-1 mt-3 font-poppins text-sm font-semibold first:mt-0">{cite(children)}</h4>,
      table: ({ children }) => (
        <div tabIndex={0} role="region" aria-label="Table" className="my-2 overflow-x-auto rounded border border-border">
          <table className="min-w-full text-sm tabular-nums">{children}</table>
        </div>
      ),
      th: ({ children }) => <th className="bg-muted px-3 py-1.5 text-left font-medium">{cite(children)}</th>,
      td: ({ children }) => <td className="border-t border-border px-3 py-1.5">{cite(children)}</td>,
      code: ({ children }) => <code className="rounded bg-muted px-1 py-0.5 font-mono text-[0.85em]">{children}</code>,
    };
  }, [citations, onOpenCitation]);

  return (
    <div className="max-w-[72ch] break-words text-sm leading-relaxed sm:text-[15px]">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {content}
      </ReactMarkdown>
    </div>
  );
});
