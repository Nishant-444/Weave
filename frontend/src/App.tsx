import { useState, useEffect, useRef } from "react";
import { Header } from "@/components/Header";
import { IngestionZone } from "@/components/IngestionZone";
import { DocumentList } from "@/components/DocumentList";
import { ChatPanel } from "@/components/ChatPanel";
import { InsightCards } from "@/components/InsightCards";
import { CitationModal } from "@/components/CitationModal";
import { DocumentInspectorModal } from "@/components/DocumentInspectorModal";
import { NewCollectionModal } from "@/components/NewCollectionModal";
import { ServerNotice } from "@/components/ServerNotice";
import {
  Collection,
  DocumentItem,
  ChatMessage,
  Citation,
  Insight,
  JobProgressEvent,
} from "@/types";
import { apiUrl } from "@/lib/api";
import { waitForServer } from "@/lib/health";

const MAX_HISTORY_MESSAGES = 6;
const WAKING_NOTICE_DELAY_MS = 2_500; // an awake server answers sooner, so no notice flashes up

export function App() {
  // Server State
  const [serverState, setServerState] = useState<"connecting" | "waking" | "ready" | "unavailable">("connecting");
  const [connectAttempt, setConnectAttempt] = useState(0);
  const [demoMode, setDemoMode] = useState(false);
  const canEdit = serverState === "ready" && !demoMode; // unknown until the server answers

  // State
  const [collections, setCollections] = useState<Collection[]>([]);
  const [activeCollection, setActiveCollection] = useState<Collection | null>(null);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [insights, setInsights] = useState<{ collectionId: string; items: Insight[] } | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);

  // Lets slow responses check that their collection is still the one on screen
  const activeCollectionId = useRef<string | undefined>(undefined);
  activeCollectionId.current = activeCollection?.id;
  const latestInsightsRequest = useRef(0);

  // Ingestion State
  const [activeJob, setActiveJob] = useState<JobProgressEvent | null>(null);
  const [isUploading, setIsUploading] = useState(false);

  // Streaming State
  const [isStreaming, setIsStreaming] = useState(false);
  const activeChatRequest = useRef<AbortController | null>(null);

  // Modals
  const [selectedCitation, setSelectedCitation] = useState<Citation | null>(null);
  const [inspectingDoc, setInspectingDoc] = useState<DocumentItem | null>(null);
  const [isNewCollectionOpen, setIsNewCollectionOpen] = useState(false);

  // 1. Initial Load: wait for the server, then load collections
  useEffect(() => {
    const controller = new AbortController();
    const noticeTimer = setTimeout(() => setServerState("waking"), WAKING_NOTICE_DELAY_MS);

    waitForServer(controller.signal).then((health) => {
      clearTimeout(noticeTimer);
      if (controller.signal.aborted) return;
      if (!health) {
        setServerState("unavailable");
        return;
      }
      setDemoMode(health.demo_mode ?? false);
      setServerState("ready");
      fetchCollections();
    });

    return () => {
      clearTimeout(noticeTimer);
      controller.abort();
    };
  }, [connectAttempt]);

  const retryConnection = () => {
    setServerState("waking");
    setConnectAttempt((attempt) => attempt + 1);
  };

  // 2. Fetch documents and insights when activeCollection changes
  useEffect(() => {
    if (activeCollection) {
      fetchDocuments(activeCollection.id);
      fetchInsights(activeCollection.id);
    }
  }, [activeCollection]);

  // 3. A conversation belongs to one collection, so start again when it changes
  useEffect(() => {
    resetChat();
  }, [activeCollection?.id]);

  const resetChat = () => {
    activeChatRequest.current?.abort();
    activeChatRequest.current = null;
    setIsStreaming(false);
    setMessages([]);
  };

  const fetchCollections = async () => {
    try {
      const res = await fetch(apiUrl("/collections"));
      if (res.ok) {
        const data: Collection[] = await res.json();
        setCollections(data);
        if (data.length > 0 && !activeCollection) {
          const defaultCol = data.find((c) => c.name === "Default") || data[0];
          setActiveCollection(defaultCol);
        }
      }
    } catch (e) {
      console.error("Failed to fetch collections:", e);
    }
  };

  const fetchDocuments = async (colId: string) => {
    try {
      const res = await fetch(apiUrl(`/documents?collection_id=${colId}`));
      if (res.ok) {
        const data: DocumentItem[] = await res.json();
        if (colId === activeCollectionId.current) setDocuments(data);
      }
    } catch (e) {
      console.error("Failed to fetch documents:", e);
    }
  };

  const fetchInsights = async (colId: string) => {
    if (colId !== activeCollectionId.current) return;
    const request = ++latestInsightsRequest.current;
    setInsights(null);
    try {
      const res = await fetch(apiUrl(`/insights?collection_id=${colId}`));
      if (res.ok) {
        const data: Insight[] = await res.json();
        if (request === latestInsightsRequest.current) setInsights({ collectionId: colId, items: data });
      }
    } catch (e) {
      console.error("Failed to fetch insights:", e);
    }
  };

  // 4. Upload File Handler
  const handleUploadFile = async (file: File) => {
    if (!activeCollection) return;
    setIsUploading(true);

    const formData = new FormData();
    formData.append("file", file);
    formData.append("collection_id", activeCollection.id);

    try {
      const res = await fetch(apiUrl("/upload"), {
        method: "POST",
        body: formData,
      });

      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || "Upload failed");
      }

      const uploadData = await res.json();
      const jobId = uploadData.job_id;

      // Subscribe to live SSE progress stream
      const eventSource = new EventSource(apiUrl(`/ingest/progress/${jobId}`));

      eventSource.addEventListener("progress", (e) => {
        try {
          const progress: JobProgressEvent = JSON.parse(e.data);
          setActiveJob(progress);

          if (progress.stage === "done" || progress.stage === "failed") {
            eventSource.close();
            setIsUploading(false);
            fetchDocuments(activeCollection.id);
            fetchInsights(activeCollection.id);
            setTimeout(() => setActiveJob(null), 5000);
          }
        } catch (err) {
          console.error("Error parsing SSE event:", err);
        }
      });

      eventSource.onerror = () => {
        eventSource.close();
        setIsUploading(false);
        fetchDocuments(activeCollection.id);
        fetchInsights(activeCollection.id);
      };
    } catch (err: any) {
      console.error("Upload error:", err);
      setIsUploading(false);
      alert(err.message || "Failed to upload document");
    }
  };

  // 5. Delete Document Handler
  const handleDeleteDoc = async (docId: string) => {
    if (!confirm("Are you sure you want to delete this document and all its chunks/tables?")) {
      return;
    }
    try {
      const res = await fetch(apiUrl(`/document/${docId}`), { method: "DELETE" });
      if (res.ok && activeCollection) {
        fetchDocuments(activeCollection.id);
        fetchInsights(activeCollection.id);
      }
    } catch (e) {
      console.error("Failed to delete document:", e);
    }
  };

  // 6. Create Collection Handler
  const handleCreateCollection = async (name: string, description?: string) => {
    const res = await fetch(apiUrl("/collections"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, description }),
    });

    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Failed to create collection");
    }

    const newCol: Collection = await res.json();
    setCollections((prev) => [...prev, newCol]);
    setActiveCollection(newCol);
  };

  // 7. Send Chat Message (SSE Streaming)
  const handleSendMessage = async (query: string) => {
    if (!activeCollection || isStreaming) return;

    const userMessage: ChatMessage = {
      id: crypto.randomUUID(),
      role: "user",
      content: query,
      timestamp: new Date().toISOString(),
    };

    const assistantMessageId = crypto.randomUUID();
    const initialAssistantMessage: ChatMessage = {
      id: assistantMessageId,
      role: "assistant",
      content: "",
      isStreaming: true,
      timestamp: new Date().toISOString(),
    };

    const history = messages
      .filter((msg) => !msg.isStreaming && !msg.isError && msg.content.trim())
      .slice(-MAX_HISTORY_MESSAGES)
      .map(({ role, content }) => ({ role, content }));

    const request = new AbortController();
    activeChatRequest.current = request;

    setMessages((prev) => [...prev, userMessage, initialAssistantMessage]);
    setIsStreaming(true);

    try {
      const response = await fetch(apiUrl("/chat"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query,
          collection_id: activeCollection.id,
          history,
        }),
        signal: request.signal,
      });

      if (!response.ok) {
        // The server explains limits (429) and failures (500) in "detail". Validation errors send a list instead.
        const body = await response.json().catch(() => null);
        throw new Error(typeof body?.detail === "string" ? body.detail : "Chat request failed");
      }

      const reader = response.body?.getReader();
      const decoder = new TextDecoder();

      if (!reader) {
        throw new Error("No response body stream");
      }

      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const normalized = buffer.replace(/\r\n/g, "\n");
        const blocks = normalized.split("\n\n");
        buffer = blocks.pop() || "";

        for (const block of blocks) {
          if (!block.trim()) continue;

          let eventType = "message";
          let dataStr = "";

          const blockLines = block.split("\n");
          for (const line of blockLines) {
            const trimmed = line.trim();
            if (trimmed.startsWith("event:")) {
              eventType = trimmed.replace("event:", "").trim();
            } else if (trimmed.startsWith("data:")) {
              dataStr = trimmed.replace("data:", "").trim();
            }
          }

          if (!dataStr) continue;

          try {
            const parsed = JSON.parse(dataStr);

            if (eventType === "routing") {
              setMessages((prev) =>
                prev.map((msg) =>
                  msg.id === assistantMessageId
                    ? {
                        ...msg,
                        route: parsed.route,
                        routeReason: parsed.reason,
                        searchedFor:
                          parsed.standalone_query !== query ? parsed.standalone_query : undefined,
                      }
                    : msg
                )
              );
            } else if (eventType === "token") {
              setMessages((prev) =>
                prev.map((msg) =>
                  msg.id === assistantMessageId
                    ? { ...msg, content: msg.content + parsed.token }
                    : msg
                )
              );
            } else if (eventType === "citations") {
              const citList: Citation[] = parsed.citations || [];
              const sqlCit = citList.find((c) => c.type === "sql_query");
              setMessages((prev) =>
                prev.map((msg) =>
                  msg.id === assistantMessageId
                    ? {
                        ...msg,
                        citations: citList,
                        sqlQuery: sqlCit?.sql_query || null,
                      }
                    : msg
                )
              );
            } else if (eventType === "error") {
              setMessages((prev) =>
                prev.map((msg) =>
                  msg.id === assistantMessageId
                    ? {
                        ...msg,
                        content: parsed.error || "An error occurred while generating the response.",
                        isStreaming: false,
                        isError: true,
                      }
                    : msg
                )
              );
            } else if (eventType === "done") {
              setMessages((prev) =>
                prev.map((msg) =>
                  msg.id === assistantMessageId
                    ? { ...msg, isStreaming: false }
                    : msg
                )
              );
            }
          } catch {
            // Ignore non-JSON raw strings
          }
        }
      }
    } catch (err: any) {
      if (request.signal.aborted) return;
      console.error("Chat error:", err);
      setMessages((prev) =>
        prev.map((msg) =>
          msg.id === assistantMessageId
            ? {
                ...msg,
                content: err.message || "Unable to retrieve response.",
                isStreaming: false,
                isError: true,
              }
            : msg
        )
      );
    } finally {
      // After a reset, a newer request may already be running
      if (activeChatRequest.current === request) {
        activeChatRequest.current = null;
        setIsStreaming(false);
      }
    }
  };

  return (
    <div className="flex h-screen w-screen flex-col bg-background text-foreground overflow-hidden font-sans">
      {/* Top Navbar */}
      <Header
        collections={collections}
        activeCollection={activeCollection}
        onSelectCollection={setActiveCollection}
        onOpenNewCollection={() => setIsNewCollectionOpen(true)}
        onClearChat={resetChat}
        demoMode={demoMode}
        canEdit={canEdit}
      />

      {(serverState === "waking" || serverState === "unavailable") && (
        <ServerNotice state={serverState} onRetry={retryConnection} />
      )}

      {/* Main Two-Pane Workspace. Small screens stack it, with the chat first. */}
      <main className="flex flex-1 flex-col gap-4 overflow-y-auto p-4 lg:flex-row lg:overflow-hidden">
        {/* Left Pane: Ingestion & Document Explorer (Fixed Width) */}
        <div className="order-2 lg:order-1 w-full lg:w-[400px] xl:w-[430px] flex flex-col gap-4 shrink-0 lg:overflow-y-auto">
          {canEdit && (
            <IngestionZone
              onUploadFile={handleUploadFile}
              activeJob={activeJob}
              isUploading={isUploading}
            />
          )}
          <DocumentList
            documents={documents}
            onInspectDoc={setInspectingDoc}
            onDeleteDoc={handleDeleteDoc}
            canEdit={canEdit}
          />
        </div>

        {/* Right Pane: Interactive RAG Chat (Fluid) */}
        <div className="order-1 lg:order-2 flex h-full shrink-0 flex-col gap-4 min-w-0 lg:flex-1 lg:shrink">
          <InsightCards
            insights={insights && insights.collectionId === activeCollection?.id ? insights.items : []}
            onOpen={setSelectedCitation}
          />
          <ChatPanel
            messages={messages}
            onSendMessage={handleSendMessage}
            onOpenCitation={setSelectedCitation}
            isStreaming={isStreaming}
            collectionName={activeCollection?.name || "Default"}
            isReady={serverState === "ready" && activeCollection !== null}
            demoMode={demoMode}
          />
        </div>
      </main>

      {/* Modals & Drawers */}
      <CitationModal
        citation={selectedCitation}
        onClose={() => setSelectedCitation(null)}
      />
      <DocumentInspectorModal
        document={inspectingDoc}
        onClose={() => setInspectingDoc(null)}
      />
      <NewCollectionModal
        isOpen={isNewCollectionOpen}
        onClose={() => setIsNewCollectionOpen(false)}
        onCreateCollection={handleCreateCollection}
      />
    </div>
  );
}

export default App;
