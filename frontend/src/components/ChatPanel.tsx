import { FormEvent, KeyboardEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { AlertCircle, ArrowDown, Check, ChevronRight, Copy, FileText, Layers, Loader2, Send, Table } from "lucide-react";
import { AnswerText } from "@/components/AnswerText";
import { FileDrop } from "@/components/FileDrop";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { ChatMessage, Citation, DocumentItem } from "@/types";
import { count } from "@/lib/utils";

// The server refuses longer questions
const MAX_QUESTION_LENGTH = 1000;
const SHOW_LENGTH_FROM = 900;
const SLOW_ANSWER_MS = 8_000;
const NEAR_BOTTOM_PX = 80;

const PROMPTS: Record<DocumentItem["type"], string[]> = {
  pdf: ["Summarize the main points of my documents", "What are the most important dates and numbers?"],
  csv: ["What is the total of each numeric column?", "What are the top 5 rows by the largest numeric column?"],
};

// These suit the sample chat, which holds the documents in backend/evals/fixtures
const SAMPLE_PROMPTS = [
  "In which town is the Northwind Cycles factory?",
  "What is the code name of the electric cargo bicycle project?",
  "Which region has the highest total revenue, and what is that total?",
  "How many units of the product Trail Helmet were sold in the South region in quarter 2024-Q2?",
];

interface ChatPanelProps {
  messages: ChatMessage[];
  isLoading: boolean;
  loadFailed: boolean;
  onReload: () => void;
  onSendMessage: (query: string, failedId?: string) => Promise<string | undefined>; // the reason, if it was not sent
  onOpenCitation: (citation: Citation) => void;
  isStreaming: boolean;
  isReady: boolean; // the server is awake and a chat is open
  isSample: boolean;
  documents: DocumentItem[] | null; // null while they load
  isUploading: boolean;
  onUploadFiles: (files: File[]) => void;
  questionsLeft: number | null; // null when it is not limited
  onBlocked?: () => void; // when set, no more questions can be asked, and this explains why
}

export function ChatPanel({
  messages,
  isLoading,
  loadFailed,
  onReload,
  onSendMessage,
  onOpenCitation,
  isStreaming,
  isReady,
  isSample,
  documents,
  isUploading,
  onUploadFiles,
  questionsLeft,
  onBlocked,
}: ChatPanelProps) {
  const [inputQuery, setInputQuery] = useState("");
  const [notSent, setNotSent] = useState<string | null>(null);
  const [isAtBottom, setIsAtBottom] = useState(true);
  const messagesRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const followsAnswer = useRef(true); // false once the reader has scrolled up

  const ready = documents?.filter((doc) => doc.status === "completed") ?? [];
  const isWaitingForFile =
    ready.length === 0 && (isUploading || (documents?.some((doc) => doc.status === "processing") ?? false));
  const hasNothingToAsk = documents !== null && ready.length === 0; // when the list did not load, the server decides
  const canAsk = isReady && !isStreaming && !hasNothingToAsk;
  const prompts = isSample
    ? SAMPLE_PROMPTS
    : (["pdf", "csv"] as const).filter((type) => ready.some((doc) => doc.type === type)).flatMap((type) => PROMPTS[type]);

  // Scroll only the messages: scrollIntoView would also move the page on small screens
  const scrollToBottom = (behavior: ScrollBehavior = "auto") => {
    followsAnswer.current = true;
    messagesRef.current?.scrollTo({ top: messagesRef.current.scrollHeight, behavior });
  };

  const handleScroll = () => {
    const list = messagesRef.current;
    if (!list) return;
    const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < NEAR_BOTTOM_PX;
    followsAnswer.current = atBottom;
    setIsAtBottom(atBottom);
  };

  useLayoutEffect(() => {
    if (messages.length === 0) followsAnswer.current = true; // a different chat, or a cleared one
    else if (followsAnswer.current) scrollToBottom();
  }, [messages]);

  // The box grows with the question, up to its largest height
  useLayoutEffect(() => {
    const box = textareaRef.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${box.scrollHeight + 2}px`; // and its border
  }, [inputQuery]);

  const ask = async (query: string, failedId?: string) => {
    if (!canAsk) return;
    if (onBlocked) {
      onBlocked(); // the question stays in the box
      return;
    }
    if (!failedId) setInputQuery("");
    setNotSent(null);
    followsAnswer.current = true;
    const problem = await onSendMessage(query, failedId);
    if (problem) {
      setNotSent(problem);
      setInputQuery((typed) => typed || query); // so that it does not have to be typed again
    }
  };

  const handleSubmit = (e?: FormEvent) => {
    e?.preventDefault();
    if (inputQuery.trim()) ask(inputQuery.trim());
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      handleSubmit();
    }
  };

  const status = isWaitingForFile
    ? "Getting your file ready. You can ask about it in a moment."
    : questionsLeft !== null
      ? `${count(questionsLeft, "question")} left in your trial`
      : null;

  return (
    <section
      aria-label="Chat"
      className="relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border border-border bg-card"
    >
      <div
        ref={messagesRef}
        onScroll={handleScroll}
        tabIndex={messages.length > 0 ? 0 : undefined}
        role="region"
        aria-label="Messages"
        className="min-h-0 flex-1 overflow-y-auto p-3 focus-visible:-outline-offset-2 sm:p-5"
      >
        {isLoading ? (
          <div role="status" className="flex min-h-full items-center justify-center">
            <Loader2 aria-label="Loading messages" className="h-5 w-5 animate-spin text-muted-foreground" />
          </div>
        ) : loadFailed ? (
          <div role="alert" className="flex min-h-full flex-col items-center justify-center gap-3 text-center">
            <p className="text-sm">This chat could not be loaded.</p>
            <Button variant="outline" onClick={onReload}>
              Try again
            </Button>
          </div>
        ) : messages.length === 0 ? (
          <div className="mx-auto flex min-h-full w-full max-w-xl flex-col items-center justify-center py-4 text-center">
            {isWaitingForFile ? (
              <>
                <Loader2 aria-hidden className="mb-3 h-6 w-6 animate-spin text-muted-foreground" />
                <h2 className="font-poppins text-lg font-semibold">Getting your file ready</h2>
                <p className="mt-1 text-sm text-muted-foreground">This usually takes less than a minute.</p>
              </>
            ) : hasNothingToAsk ? (
              <>
                <h2 className="font-poppins text-lg font-semibold">Add a document to start</h2>
                <p className="mb-5 mt-1 text-sm text-muted-foreground">
                  Then ask about it here, and check each answer against its source.
                </p>
                {!isSample && (
                  <div className="w-full max-w-md">
                    <FileDrop
                      title="Add a PDF or CSV"
                      hint="Choose files, or drop them here"
                      onFiles={onUploadFiles}
                      isDisabled={!isReady}
                      multiple
                      className="py-9"
                    />
                  </div>
                )}
              </>
            ) : (
              <>
                <h2 className="text-balance font-poppins text-lg font-semibold">
                  {isSample ? "Ask about Northwind Cycles, our made-up company" : "What do you want to know?"}
                </h2>
                <p className="mt-1 text-pretty text-sm text-muted-foreground">
                  Weave finds passages in PDFs, and calculates exact answers from CSVs.
                </p>
                {prompts.length > 0 && (
                  <ul className="mt-5 w-full divide-y divide-border overflow-hidden rounded-lg border border-border text-left">
                    {prompts.map((prompt) => (
                      <li key={prompt}>
                        <button
                          type="button"
                          onClick={() => {
                            setInputQuery(prompt);
                            textareaRef.current?.focus();
                          }}
                          className="flex min-h-11 w-full items-center gap-2 px-3 py-2.5 text-left text-sm transition-colors hover:bg-muted focus-visible:-outline-offset-2"
                        >
                          <span className="flex-1">{prompt}</span>
                          <ChevronRight aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </div>
        ) : (
          <ol className="space-y-5">
            {messages.map((msg, idx) => (
              <li key={msg.id}>
                {msg.role === "user" ? (
                  <p className="ml-auto w-fit max-w-[85%] whitespace-pre-wrap break-words rounded-xl bg-primary px-4 py-2.5 text-sm leading-relaxed text-primary-foreground sm:text-[15px]">
                    <span className="sr-only">You asked: </span>
                    {msg.content}
                  </p>
                ) : msg.isError ? (
                  <FailedAnswer
                    message={msg.content}
                    onRetry={
                      msg.canRetry && idx === messages.length - 1 && canAsk
                        ? () => ask(messages[idx - 1].content, msg.id)
                        : undefined
                    }
                  />
                ) : (
                  <Answer message={msg} onOpenCitation={onOpenCitation} />
                )}
              </li>
            ))}
          </ol>
        )}
      </div>

      <p role="status" className="sr-only">
        {messages.length > 0 && (isStreaming ? "Weave is answering." : "The answer is ready.")}
      </p>

      <div className="relative border-t border-border p-3">
        {!isAtBottom && messages.length > 0 && (
          <Button
            variant="outline"
            size="icon"
            aria-label="Go to the latest message"
            onClick={() => scrollToBottom("smooth")}
            className="absolute -top-12 left-1/2 -translate-x-1/2 rounded-full bg-card shadow-md"
          >
            <ArrowDown className="h-4 w-4" />
          </Button>
        )}
        {status && (
          <p role="status" className="mb-2 px-1 text-xs text-muted-foreground">
            {status}
          </p>
        )}
        {notSent && (
          <p role="alert" className="mb-2 px-1 text-sm text-destructive">
            {notSent}
          </p>
        )}
        <form onSubmit={handleSubmit} className="flex items-end gap-2">
          <Textarea
            ref={textareaRef}
            aria-label="Your question"
            value={inputQuery}
            onChange={(e) => setInputQuery(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={hasNothingToAsk && !isWaitingForFile ? "Add a document first" : "Ask about your documents"}
            // 16 pixels on phones, because Safari zooms in on anything smaller
            className="max-h-40 min-h-[44px] flex-1 resize-none py-2.5 text-base sm:text-[15px]"
            rows={1}
            maxLength={MAX_QUESTION_LENGTH}
          />
          <Button
            type="submit"
            size="icon"
            aria-label="Send"
            disabled={!inputQuery.trim() || !canAsk}
            className="h-11 w-11 shrink-0 rounded-lg"
          >
            <Send className="h-4 w-4" />
          </Button>
        </form>
        {inputQuery.length >= SHOW_LENGTH_FROM && (
          <p className="mt-1.5 px-1 text-xs tabular-nums text-muted-foreground">
            {inputQuery.length} of {MAX_QUESTION_LENGTH} characters
          </p>
        )}
      </div>
    </section>
  );
}

function Answer({ message, onOpenCitation }: { message: ChatMessage; onOpenCitation: (citation: Citation) => void }) {
  const isSql = message.route === "sql";
  if (!message.content && message.isStreaming) return <Waiting route={message.route} />;

  return (
    <article aria-label="Answer" className="max-w-3xl space-y-3">
      {/* A rewritten follow-up is shown, so that a wrong rewrite is visible */}
      {message.searchedFor && (
        <p className="break-words text-xs text-muted-foreground">
          Understood as: <span className="text-foreground">{message.searchedFor}</span>
        </p>
      )}

      <AnswerText content={message.content} citations={message.citations} onOpenCitation={onOpenCitation} />

      {message.citations && message.citations.length > 0 && (
        <ul aria-label="Sources" className="flex flex-wrap gap-1.5">
          {message.citations.map((citation) => {
            const Icon = citation.type === "pdf" ? FileText : Table;
            return (
              <li key={citation.id} className="min-w-0 max-w-full">
                <button
                  type="button"
                  onClick={() => onOpenCitation(citation)}
                  className="flex min-h-8 max-w-full items-center gap-1.5 rounded-md border border-border bg-background px-2 text-xs transition-colors hover:bg-muted"
                >
                  <span className="font-semibold tabular-nums">{citation.id}</span>
                  <Icon aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="max-w-[220px] truncate">{citation.source_file}</span>
                  {citation.page_num && (
                    <span className="shrink-0 text-muted-foreground">
                      {citation.type === "pdf" ? "page" : "row"} {citation.page_num}
                    </span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {message.unsaved && (
        <p role="status" className="text-xs text-muted-foreground">
          {message.unsaved === "failed"
            ? "This answer could not be saved, so it will disappear when you refresh."
            : "The connection was lost, so this answer may not have been saved."}
        </p>
      )}

      {!message.isStreaming && (
        <div className="flex flex-wrap items-start gap-x-1 gap-y-2 text-xs text-muted-foreground">
          <CopyButton text={message.content} />
          {message.route && (
            <details className="group min-w-0 flex-1">
              <summary className="flex min-h-8 w-fit cursor-pointer list-none items-center gap-1.5 rounded-md px-2 hover:bg-muted hover:text-foreground [&::-webkit-details-marker]:hidden">
                {isSql ? <Table aria-hidden className="h-3.5 w-3.5" /> : <Layers aria-hidden className="h-3.5 w-3.5" />}
                {isSql ? "Calculated from your table" : "Searched your documents"}
                <ChevronRight aria-hidden className="h-3.5 w-3.5 transition-transform group-open:rotate-90" />
              </summary>
              <div className="mt-1 space-y-2 px-2">
                {message.routeReason && <p>Why: {message.routeReason}</p>}
                {message.sqlQuery && (
                  <pre
                    tabIndex={0}
                    aria-label="The query that calculated it"
                    className="whitespace-pre-wrap break-words rounded-md border border-border bg-background p-2.5 font-mono leading-relaxed text-foreground"
                  >
                    <code>{message.sqlQuery}</code>
                  </pre>
                )}
              </div>
            </details>
          )}
        </div>
      )}
    </article>
  );
}

/** What is happening before the first word, which can take several seconds. */
function Waiting({ route }: { route?: ChatMessage["route"] }) {
  const [isSlow, setIsSlow] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setIsSlow(true), SLOW_ANSWER_MS);
    return () => clearTimeout(timer);
  }, []);

  return (
    <div className="flex items-center gap-2 py-1 text-sm text-muted-foreground">
      <Loader2 aria-hidden className="h-4 w-4 shrink-0 animate-spin" />
      <span>
        {!route
          ? "Reading your question…"
          : route === "sql"
            ? "Calculating from your table…"
            : "Searching your documents…"}
        {isSlow && " Still working. Some answers take up to 20 seconds."}
      </span>
    </div>
  );
}

function FailedAnswer({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div
      role="alert"
      className="flex w-fit max-w-3xl flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2.5 text-sm"
    >
      <AlertCircle aria-hidden className="h-4 w-4 shrink-0 text-destructive" />
      <p className="min-w-0 flex-1 basis-48">{message}</p>
      {onRetry && (
        <Button variant="outline" size="sm" onClick={onRetry}>
          Ask again
        </Button>
      )}
    </div>
  );
}

function CopyButton({ text }: { text: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const timer = setTimeout(() => setState("idle"), 2_000);
    return () => clearTimeout(timer);
  }, [state]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text.replace(/\s*(\[\d+(\s*,\s*\d+)*\]|【[^】]*】)/g, "")); // without the source numbers
      setState("copied");
    } catch {
      setState("failed");
    }
  };

  return (
    <button
      type="button"
      onClick={copy}
      className="flex min-h-8 items-center gap-1.5 rounded-md px-2 hover:bg-muted hover:text-foreground"
    >
      {state === "copied" ? <Check aria-hidden className="h-3.5 w-3.5" /> : <Copy aria-hidden className="h-3.5 w-3.5" />}
      <span aria-live="polite">{state === "copied" ? "Copied" : state === "failed" ? "Could not copy" : "Copy"}</span>
    </button>
  );
}
