import { useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, FileText, Loader2, Table } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { CSVPreviewResponse, CSVSchemaResponse, DocumentFullTextResponse, DocumentItem, DocumentPage } from "@/types";
import { apiFetch } from "@/lib/api";
import { count } from "@/lib/utils";

const PREVIEW_ROWS = 25;

interface DocumentInspectorModalProps {
  document: DocumentItem;
  page?: number; // the page to start on
  onClose: () => void;
}

type Content = { pdf: DocumentFullTextResponse } | { schema: CSVSchemaResponse; preview: CSVPreviewResponse };

/** The text of a PDF, or the first rows of a CSV, as Weave read them. */
export function DocumentInspectorModal({ document, page, onClose }: DocumentInspectorModalProps) {
  const [content, setContent] = useState<Content | null>(null);
  const [hasFailed, setHasFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const isPdf = document.type === "pdf";

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const read = async (path: string) => {
      const res = await apiFetch(`/document/${document.id}/${path}`, { signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res.json();
    };

    const load = async () => {
      setHasFailed(false);
      try {
        if (isPdf) {
          const pdf = await read("text");
          if (!signal.aborted) setContent({ pdf });
        } else {
          const [schema, preview] = await Promise.all([read("csv-schema"), read(`csv-preview?limit=${PREVIEW_ROWS}`)]);
          if (!signal.aborted) setContent({ schema, preview });
        }
      } catch (e) {
        if (signal.aborted) return;
        console.error("Failed to open the document:", e);
        setHasFailed(true);
      }
    };
    load();
    return () => controller.abort();
  }, [document.id, isPdf, attempt]);

  return (
    <Dialog
      title={document.filename}
      description={count(document.total_pages, isPdf ? "page" : "row")}
      icon={isPdf ? <FileText className="h-4 w-4" /> : <Table className="h-4 w-4" />}
      onClose={onClose}
      className="max-w-4xl"
    >
      {hasFailed ? (
        <div role="alert" className="flex flex-col items-center gap-3 py-12 text-center">
          <p className="text-sm">This document could not be opened.</p>
          <Button variant="outline" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </Button>
        </div>
      ) : !content ? (
        <div role="status" className="flex items-center justify-center gap-2 py-16 text-sm text-muted-foreground">
          <Loader2 aria-hidden className="h-5 w-5 animate-spin" />
          Opening the document…
        </div>
      ) : "pdf" in content ? (
        <PdfPages pages={content.pdf.pages} startPage={page} />
      ) : (
        <CsvTable schema={content.schema} preview={content.preview} />
      )}
    </Dialog>
  );
}

function PdfPages({ pages, startPage }: { pages: DocumentPage[]; startPage?: number }) {
  const [index, setIndex] = useState(() => Math.max(0, pages.findIndex((p) => p.page_num === startPage)));
  const [search, setSearch] = useState("");
  const term = search.trim().toLowerCase();

  // While searching, the buttons move between the pages that contain the words
  const matches = useMemo(
    () => pages.flatMap((p, i) => (p.text.toLowerCase().includes(term) ? [i] : [])),
    [pages, term]
  );
  const previous = [...matches].reverse().find((i) => i < index);
  const next = matches.find((i) => i > index);
  const current = pages[index];

  const handleSearch = (value: string) => {
    setSearch(value);
    const wanted = value.trim().toLowerCase();
    if (!wanted || current?.text.toLowerCase().includes(wanted)) return;
    const first = pages.findIndex((p) => p.text.toLowerCase().includes(wanted));
    if (first >= 0) setIndex(first);
  };

  return (
    <>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="flex items-center gap-1">
          <Button
            variant="outline"
            size="icon"
            aria-label={term ? "Previous page with a match" : "Previous page"}
            disabled={previous === undefined}
            onClick={() => previous !== undefined && setIndex(previous)}
          >
            <ChevronLeft className="h-4 w-4" />
          </Button>
          <span aria-live="polite" className="px-2 text-sm tabular-nums">
            Page {current?.page_num ?? 0} of {pages.length}
          </span>
          <Button
            variant="outline"
            size="icon"
            aria-label={term ? "Next page with a match" : "Next page"}
            disabled={next === undefined}
            onClick={() => next !== undefined && setIndex(next)}
          >
            <ChevronRight className="h-4 w-4" />
          </Button>
        </div>
        <Input
          type="search"
          aria-label="Find in this document"
          placeholder="Find in this document"
          value={search}
          onChange={(e) => handleSearch(e.target.value)}
          className="w-full text-base sm:ml-auto sm:w-56 sm:text-sm"
        />
        {term && (
          <p role="status" className="w-full text-sm text-muted-foreground">
            {matches.length === 0 ? "No page contains that." : `Found on ${count(matches.length, "page")}.`}
          </p>
        )}
      </div>
      <div
        key={index} // starts each page at its top
        tabIndex={0}
        role="region"
        aria-label="Page text"
        className="min-h-48 flex-1 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-background p-4 text-sm leading-relaxed"
      >
        {current?.text ? <Highlighted text={current.text} term={term} /> : "There is no text on this page."}
      </div>
    </>
  );
}

function Highlighted({ text, term }: { text: string; term: string }) {
  if (!term) return <>{text}</>;
  const parts = text.split(new RegExp(`(${term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi"));
  return <>{parts.map((part, i) => (i % 2 ? <mark key={i} className="bg-amber-200">{part}</mark> : part))}</>;
}

function CsvTable({ schema, preview }: { schema: CSVSchemaResponse; preview: CSVPreviewResponse }) {
  const columnOf = (name: string) => schema.column_definitions.find((c) => c.name === name);
  return (
    <>
      <div
        tabIndex={0}
        role="region"
        aria-label="Table"
        className="min-h-48 flex-1 overflow-auto rounded-lg border border-border bg-background"
      >
        <table className="w-full text-left text-sm">
          <thead className="sticky top-0 bg-muted">
            <tr>
              {preview.columns.map((name) => (
                <th key={name} title={columnOf(name)?.data_type} className="whitespace-nowrap px-3 py-2 font-medium">
                  {columnOf(name)?.original_name ?? name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {preview.rows.map((row, i) => (
              <tr key={i} className="border-t border-border">
                {preview.columns.map((name) => (
                  <td key={name} title={String(row[name] ?? "")} className="max-w-[220px] truncate px-3 py-1.5">
                    {row[name] === null || row[name] === undefined ? (
                      <span className="text-muted-foreground">empty</span>
                    ) : (
                      String(row[name])
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {schema.row_count > preview.rows.length && (
        <p className="text-sm text-muted-foreground">
          Showing the first {preview.rows.length} of {schema.row_count.toLocaleString("en")} rows. Answers use all of them.
        </p>
      )}
    </>
  );
}
