import React, { useState, useRef, useEffect } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Send, Sparkles, Terminal, Code2, Bot, Loader2, User, Layers, FileText, Table } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { ChatMessage, Citation } from "@/types";

// The server refuses longer questions
const MAX_QUESTION_LENGTH = 1000;

const DEFAULT_PROMPTS = [
  {
    title: "Summary (PDF)",
    query: "Summarize the main points of my documents",
    type: "semantic",
  },
  {
    title: "Author (PDF)",
    query: "Who is the author?",
    type: "semantic",
  },
  {
    title: "Column Totals (CSV)",
    query: "What is the total of each numeric column?",
    type: "sql",
  },
  {
    title: "Top Rows (CSV)",
    query: "What are the top 5 rows by the largest numeric column?",
    type: "sql",
  },
];

// These suit the sample chat, which holds the documents in backend/evals/fixtures
const SAMPLE_PROMPTS = [
  {
    title: "Find a fact (PDF)",
    query: "In which town is the Northwind Cycles factory?",
    type: "semantic",
  },
  {
    title: "Look up a name (PDF)",
    query: "What is the code name of the electric cargo bicycle project?",
    type: "semantic",
  },
  {
    title: "Compare totals (CSV)",
    query: "Which region has the highest total revenue, and what is that total?",
    type: "sql",
  },
  {
    title: "Filter rows (CSV)",
    query: "How many units of the product Trail Helmet were sold in the South region in quarter 2024-Q2?",
    type: "sql",
  },
];

interface ChatPanelProps {
  messages: ChatMessage[];
  isLoading: boolean;
  loadFailed: boolean;
  onReload: () => void;
  onSendMessage: (query: string) => Promise<string | undefined>; // the reason, if it was not sent
  onOpenCitation: (citation: Citation) => void;
  isStreaming: boolean;
  collectionName: string;
  isReady: boolean; // the server is awake and a chat is open
  isSample: boolean;
  isWaitingForFile: boolean; // there is nothing to ask about yet
  questionsLeft: number | null; // null when it is not limited
  onBlocked?: () => void; // when set, no more questions can be asked, and this explains why
}

export const ChatPanel: React.FC<ChatPanelProps> = ({
  messages,
  isLoading,
  loadFailed,
  onReload,
  onSendMessage,
  onOpenCitation,
  isStreaming,
  collectionName,
  isReady,
  isSample,
  isWaitingForFile,
  questionsLeft,
  onBlocked,
}) => {
  const [inputQuery, setInputQuery] = useState("");
  const [notSent, setNotSent] = useState<string | null>(null);
  const messagesRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const suggestedPrompts = isSample ? SAMPLE_PROMPTS : DEFAULT_PROMPTS;

  const scrollToBottom = () => {
    // Scroll only the messages: scrollIntoView would also move the page on small screens
    const list = messagesRef.current;
    list?.scrollTo({ top: list.scrollHeight, behavior: "smooth" });
  };

  useEffect(() => {
    if (messages.length > 0) scrollToBottom();
  }, [messages]);

  const handleSubmit = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!inputQuery.trim() || isStreaming || !isReady || isWaitingForFile) return;
    if (onBlocked) {
      onBlocked(); // the question stays in the box
      return;
    }
    const query = inputQuery.trim();
    setInputQuery("");
    setNotSent(null);
    const problem = await onSendMessage(query);
    if (problem) {
      setNotSent(problem);
      setInputQuery((typed) => typed || query); // so that it does not have to be typed again
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  // Helper to parse text nodes and embed interactive citation badges like [1], [2] or 【4†...】
  const parseInlineCitations = (text: string, citations?: Citation[]) => {
    if (!text) return text;

    // Normalize any OpenAI internal grounding markers like 【4†L1-L4】 into clean [4],
    // and split grouped citations like [1, 3] into [1][3]
    const normalizedText = text
      .replace(/【(\d+)[^】]*】/g, "[$1]")
      .replace(/\[(\d+(?:\s*,\s*\d+)+)\]/g, (_, ids: string) =>
        ids.split(",").map((id) => `[${id.trim()}]`).join("")
      );

    if (!citations || citations.length === 0) return normalizedText;

    const parts = normalizedText.split(/(\[\d+\])/g);
    return parts.map((part, idx) => {
      const match = part.match(/^\[(\d+)\]$/);
      if (match) {
        const citId = parseInt(match[1], 10);
        const foundCit = citations.find((c) => c.id === citId);
        if (foundCit) {
          return (
            <button
              key={idx}
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenCitation(foundCit);
              }}
              className="inline-flex items-center gap-0.5 mx-0.5 px-1.5 py-0.5 rounded border border-border bg-secondary text-foreground text-[11px] font-mono font-semibold hover:bg-primary hover:text-primary-foreground transition-all cursor-pointer shadow-2xs"
              title={`View Source: ${foundCit.source_file} (Page ${foundCit.page_num || "N/A"})`}
            >
              [{citId}]
            </button>
          );
        }
      }
      return part;
    });
  };

  // Custom Markdown renderer with citations support
  const renderMessageContent = (content: string, citations?: Citation[]) => {
    return (
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          p: ({ children }) => (
            <p className="mb-2.5 last:mb-0 leading-relaxed text-xs sm:text-sm">
              {React.Children.map(children, (child) =>
                typeof child === "string" ? parseInlineCitations(child, citations) : child
              )}
            </p>
          ),
          strong: ({ children }) => (
            <strong className="font-semibold text-foreground">
              {React.Children.map(children, (child) =>
                typeof child === "string" ? parseInlineCitations(child, citations) : child
              )}
            </strong>
          ),
          li: ({ children }) => (
            <li className="mb-1.5 leading-relaxed text-xs sm:text-sm">
              {React.Children.map(children, (child) =>
                typeof child === "string" ? parseInlineCitations(child, citations) : child
              )}
            </li>
          ),
          ul: ({ children }) => (
            <ul className="list-disc pl-5 my-2 space-y-1 text-xs sm:text-sm">
              {children}
            </ul>
          ),
          ol: ({ children }) => (
            <ol className="list-decimal pl-5 my-2 space-y-1 text-xs sm:text-sm">
              {children}
            </ol>
          ),
          h1: ({ children }) => <h1 className="font-poppins text-base font-bold my-2">{children}</h1>,
          h2: ({ children }) => <h2 className="font-poppins text-sm font-bold my-2">{children}</h2>,
          h3: ({ children }) => <h3 className="font-poppins text-xs font-semibold my-1.5">{children}</h3>,
          table: ({ children }) => (
            <div className="overflow-x-auto my-2 rounded border border-border">
              <table className="min-w-full divide-y divide-border text-xs">{children}</table>
            </div>
          ),
          th: ({ children }) => <th className="bg-muted px-2.5 py-1.5 font-mono font-medium text-left">{children}</th>,
          td: ({ children }) => <td className="px-2.5 py-1.5 border-t border-border/60">{children}</td>,
          code: ({ children }) => (
            <code className="px-1.5 py-0.5 rounded bg-muted font-mono text-[11px] border border-border/60">
              {children}
            </code>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    );
  };

  return (
    <div className="flex flex-col h-full bg-background border border-border rounded-xl shadow-sm overflow-hidden">
      {/* Chat Messages Body */}
      <div ref={messagesRef} className="flex-1 overflow-y-auto p-4 space-y-4">
        {isLoading ? (
          <div className="flex min-h-full items-center justify-center">
            <Loader2 aria-label="Loading messages" className="h-5 w-5 animate-spin text-muted-foreground" />
          </div>
        ) : loadFailed ? (
          <div role="alert" className="flex min-h-full flex-col items-center justify-center gap-3 text-center">
            <p className="text-sm">This chat could not be loaded.</p>
            <Button variant="outline" size="sm" className="text-xs font-poppins" onClick={onReload}>
              Try again
            </Button>
          </div>
        ) : messages.length === 0 ? (
          <div className="flex flex-col items-center justify-center min-h-full text-center py-6 px-2 sm:py-12 sm:px-6">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-secondary text-secondary-foreground mb-3">
              <Sparkles className="h-6 w-6 text-foreground" />
            </div>
            <h2 className="font-poppins text-lg font-bold text-foreground">
              Ask anything across your PDFs & CSVs
            </h2>
            <p className="text-xs text-muted-foreground max-w-md mt-1 mb-6">
              Weave automatically routes queries to vector similarity search for qualitative concepts, or executes exact SQL aggregations on PostgreSQL for tabular data.
            </p>

            {/* Suggested Benchmark Prompts */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 w-full max-w-xl text-left">
              {suggestedPrompts.map((p, idx) => (
                <div
                  key={idx}
                  onClick={() => {
                    setInputQuery(p.query);
                    textareaRef.current?.focus();
                  }}
                  className="p-3 rounded-lg border border-border/80 bg-card hover:bg-muted/40 hover:border-primary/40 cursor-pointer transition-all space-y-1 shadow-xs"
                >
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-poppins font-semibold text-foreground">
                      {p.title}
                    </span>
                    <Badge variant="outline" className="text-[9px] font-mono uppercase px-1 py-0">
                      {p.type}
                    </Badge>
                  </div>
                  <p className="text-xs text-muted-foreground line-clamp-2">
                    "{p.query}"
                  </p>
                </div>
              ))}
            </div>
          </div>
        ) : (
          messages.map((msg) => (
            <div
              key={msg.id}
              className={`flex gap-3 ${
                msg.role === "user" ? "justify-end" : "justify-start"
              }`}
            >
              {msg.role === "assistant" && (
                <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-primary text-primary-foreground mt-0.5 shadow-xs">
                  <Bot className="h-4 w-4" />
                </div>
              )}

              <div
                className={`flex flex-col max-w-[85%] rounded-xl px-4 py-3 shadow-xs ${
                  msg.role === "user"
                    ? "bg-primary text-primary-foreground ml-auto"
                    : "bg-card border border-border text-card-foreground"
                }`}
              >
                {/* Routing Badge for Assistant */}
                {msg.role === "assistant" && msg.route && (
                  <div className="flex items-center gap-2 mb-2 pb-1.5 border-b border-border/60">
                    <Badge
                      variant="secondary"
                      className="text-[10px] font-poppins uppercase tracking-wider font-semibold gap-1 px-1.5 py-0"
                    >
                      {msg.route === "sql" ? (
                        <>
                          <Terminal className="h-3 w-3" />
                          SQL Aggregation Path
                        </>
                      ) : (
                        <>
                          <Layers className="h-3 w-3" />
                          Semantic RAG Path
                        </>
                      )}
                    </Badge>
                    {msg.routeReason && (
                      <span className="text-[11px] text-muted-foreground truncate" title={msg.routeReason}>
                        {msg.routeReason}
                      </span>
                    )}
                  </div>
                )}

                {/* Rewritten follow-up, so that a wrong rewrite is visible */}
                {msg.searchedFor && (
                  <p className="mb-2 text-[11px] text-muted-foreground break-words">
                    Searched for: <span className="text-foreground">{msg.searchedFor}</span>
                  </p>
                )}

                {/* Message Text Content */}
                <div className="prose prose-sm dark:prose-invert max-w-none">
                  {msg.content ? (
                    renderMessageContent(msg.content, msg.citations)
                  ) : msg.isStreaming ? (
                    <div className="flex items-center gap-1.5 py-1.5 text-muted-foreground text-xs font-poppins">
                      <span className="h-2 w-2 rounded-full bg-primary/70 animate-bounce [animation-delay:-0.3s]" />
                      <span className="h-2 w-2 rounded-full bg-primary/70 animate-bounce [animation-delay:-0.15s]" />
                      <span className="h-2 w-2 rounded-full bg-primary/70 animate-bounce" />
                      <span className="ml-2 text-xs text-muted-foreground font-mono">Generating response...</span>
                    </div>
                  ) : null}
                </div>

                {/* Executed SQL Query Display */}
                {msg.sqlQuery && (
                  <div className="mt-2.5 pt-2 border-t border-border/60">
                    <div className="flex items-center justify-between text-[11px] text-muted-foreground mb-1 font-mono">
                      <span className="flex items-center gap-1">
                        <Code2 className="h-3.5 w-3.5" /> Executed PostgreSQL Query:
                      </span>
                    </div>
                    <pre className="p-2 rounded bg-muted/60 text-[11px] font-mono text-foreground overflow-x-auto border border-border/60">
                      <code>{msg.sqlQuery}</code>
                    </pre>
                  </div>
                )}

                {/* Citations Footer */}
                {msg.citations && msg.citations.length > 0 && (
                  <div className="mt-3 pt-2 border-t border-border/60 flex flex-wrap items-center gap-1.5">
                    <span className="text-[10px] font-semibold text-muted-foreground font-poppins uppercase">
                      Sources:
                    </span>
                    {msg.citations.map((cit) => (
                      <button
                        key={cit.id}
                        type="button"
                        onClick={() => onOpenCitation(cit)}
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-border bg-secondary hover:bg-muted text-[11px] font-medium text-foreground transition-colors cursor-pointer"
                      >
                        {cit.type === "pdf" ? (
                          <FileText className="h-3 w-3" />
                        ) : cit.type === "csv_row" ? (
                          <Table className="h-3 w-3" />
                        ) : (
                          <Terminal className="h-3 w-3" />
                        )}
                        <span>[{cit.id}]</span>
                        <span className="truncate max-w-[120px]">
                          {cit.source_file}
                        </span>
                        {cit.page_num && (
                          <span className="text-muted-foreground">
                            p.{cit.page_num}
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                )}

                {msg.unsaved && (
                  <p role="status" className="mt-2 text-[11px] text-muted-foreground">
                    {msg.unsaved === "failed"
                      ? "This answer could not be saved, so it will disappear when you refresh."
                      : "The connection was lost, so this answer may not have been saved."}
                  </p>
                )}
              </div>

              {msg.role === "user" && (
                <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground mt-0.5">
                  <User className="h-4 w-4" />
                </div>
              )}
            </div>
          ))
        )}
      </div>

      {/* Input Bar */}
      <div className="p-3 border-t border-border bg-card/60">
        {(isWaitingForFile || questionsLeft !== null) && (
          <p role="status" className="mb-2 px-1 text-xs text-muted-foreground">
            {isWaitingForFile
              ? "Your file is being processed. You can ask about it as soon as it is ready."
              : `${questionsLeft} ${questionsLeft === 1 ? "question" : "questions"} left`}
          </p>
        )}
        {notSent && (
          <p role="alert" className="mb-2 px-1 text-xs text-destructive">
            {notSent}
          </p>
        )}
        <form onSubmit={handleSubmit} className="flex gap-2 items-end">
          <div className="relative flex-1">
            <Textarea
              ref={textareaRef}
              value={inputQuery}
              onChange={(e) => setInputQuery(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder={`Ask Weave anything about ${collectionName ? `documents in '${collectionName}'` : "your documents"}... (Press Enter to send)`}
              className="min-h-[44px] max-h-32 resize-none text-xs pr-10 py-2.5 bg-background border-border shadow-xs focus-visible:ring-1"
              rows={1}
              maxLength={MAX_QUESTION_LENGTH}
            />
          </div>
          <Button
            type="submit"
            size="icon"
            aria-label="Send"
            disabled={!inputQuery.trim() || isStreaming || !isReady || isWaitingForFile}
            className="h-11 w-11 shrink-0 rounded-lg shadow-xs"
          >
            <Send className="h-4 w-4" />
          </Button>
        </form>
      </div>
    </div>
  );
};
