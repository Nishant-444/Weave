import { ReactNode, useState, useEffect, useRef } from "react";
import { MessagesSquare, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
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
import { apiFetch } from "@/lib/api";
import { waitForServer } from "@/lib/health";
import { readEvents } from "@/lib/sse";

const MAX_HISTORY_MESSAGES = 6;
const WAKING_NOTICE_DELAY_MS = 2_500; // an awake server answers sooner, so no notice flashes up

export function App({ account }: { account?: ReactNode }) {
  // Stops every running request when the app closes, such as after signing out. This effect must stay first:
  // React's strict mode closes and reopens the app, and the effects below need the new controller.
  const lifetime = useRef(new AbortController());
  useEffect(() => {
    lifetime.current = new AbortController();
    return () => {
      lifetime.current.abort();
      activeChatRequest.current?.abort();
    };
  }, []);
  const request = (endpoint: string, init: RequestInit = {}) =>
    apiFetch(endpoint, { signal: lifetime.current.signal, ...init });

  // Server State
  const [serverState, setServerState] = useState<"connecting" | "waking" | "ready" | "unavailable">("connecting");
  const [connectAttempt, setConnectAttempt] = useState(0);
  const [demoMode, setDemoMode] = useState(false);
  const canEdit = serverState === "ready" && !demoMode; // unknown until the server answers

  // State
  const [collections, setCollections] = useState<Collection[] | null>(null); // null until loaded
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
    const { signal } = lifetime.current;
    try {
      const res = await request("/collections");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: Collection[] = await res.json();
      setCollections(data);
      setActiveCollection((current) => current ?? data[0] ?? null);
    } catch (e) {
      if (signal.aborted) return;
      console.error("Failed to fetch collections:", e);
      setServerState("unavailable"); // offers a retry
    }
  };

  const fetchDocuments = async (colId: string) => {
    try {
      const res = await request(`/documents?collection_id=${colId}`);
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
    const requestNumber = ++latestInsightsRequest.current;
    setInsights(null);
    try {
      const res = await request(`/insights?collection_id=${colId}`);
      if (res.ok) {
        const data: Insight[] = await res.json();
        if (requestNumber === latestInsightsRequest.current) setInsights({ collectionId: colId, items: data });
      }
    } catch (e) {
      console.error("Failed to fetch insights:", e);
    }
  };

  // 4. Upload File Handler
  const handleUploadFile = async (file: File) => {
    if (!activeCollection) return;
    const { signal } = lifetime.current;
    setIsUploading(true);

    const formData = new FormData();
    formData.append("file", file);
    formData.append("collection_id", activeCollection.id);

    try {
      const res = await request("/upload", {
        method: "POST",
        body: formData,
      });

      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || "Upload failed");
      }

      const { job_id: jobId } = await res.json();
      try {
        await followProgress(jobId);
      } catch (e) {
        // The file is still being processed, so this is not a failed upload
        if (!signal.aborted) console.error("Upload progress stopped early:", e);
      }
      if (signal.aborted) return;
      setIsUploading(false);
      fetchDocuments(activeCollection.id);
      fetchInsights(activeCollection.id);
    } catch (err: any) {
      if (signal.aborted) return;
      console.error("Upload error:", err);
      setIsUploading(false);
      alert(err.message || "Failed to upload document");
    }
  };

  /** Show live progress until the file is processed, or the server stops sending. */
  const followProgress = async (jobId: string) => {
    let finished = false;
    try {
      const response = await request(`/ingest/progress/${jobId}`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      for await (const { event, data } of readEvents(response)) {
        if (event !== "progress") continue;
        const progress: JobProgressEvent = JSON.parse(data);
        setActiveJob(progress);
        if (progress.stage === "done" || progress.stage === "failed") {
          finished = true;
          setTimeout(() => setActiveJob(null), 5000);
          return;
        }
      }
    } finally {
      // The connection was lost, so the last stage would stay on screen
      if (!finished) setActiveJob(null);
    }
  };

  // 5. Delete Document Handler
  const handleDeleteDoc = async (docId: string) => {
    if (!confirm("Are you sure you want to delete this document and all its chunks/tables?")) {
      return;
    }
    try {
      const res = await request(`/document/${docId}`, { method: "DELETE" });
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
    const res = await request("/collections", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, description }),
    });

    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Failed to create the chat");
    }

    const newCol: Collection = await res.json();
    setCollections((prev) => [...(prev ?? []), newCol]);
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

    const chatRequest = new AbortController();
    activeChatRequest.current = chatRequest;

    setMessages((prev) => [...prev, userMessage, initialAssistantMessage]);
    setIsStreaming(true);

    try {
      const response = await request("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query,
          collection_id: activeCollection.id,
          history,
        }),
        signal: chatRequest.signal,
      });

      if (!response.ok) {
        // The server explains limits (429) and failures (500) in "detail". Validation errors send a list instead.
        const body = await response.json().catch(() => null);
        throw new Error(typeof body?.detail === "string" ? body.detail : "Chat request failed");
      }

      for await (const { event: eventType, data: dataStr } of readEvents(response)) {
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
    } catch (err: any) {
      if (chatRequest.signal.aborted) return;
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
      if (activeChatRequest.current === chatRequest) {
        activeChatRequest.current = null;
        setIsStreaming(false);
      }
    }
  };

  return (
    <div className="flex h-screen w-screen flex-col bg-background text-foreground overflow-hidden font-sans">
      {/* Top Navbar */}
      <Header
        collections={collections ?? []}
        activeCollection={activeCollection}
        onSelectCollection={setActiveCollection}
        onOpenNewCollection={() => setIsNewCollectionOpen(true)}
        onClearChat={resetChat}
        demoMode={demoMode}
        canEdit={canEdit}
        account={account}
      />

      {(serverState === "waking" || serverState === "unavailable") && (
        <ServerNotice state={serverState} onRetry={retryConnection} />
      )}

      {collections?.length === 0 ? (
        <main className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center">
          <div className="mb-1 flex h-12 w-12 items-center justify-center rounded-2xl bg-secondary">
            <MessagesSquare className="h-6 w-6" />
          </div>
          <h2 className="font-poppins text-lg font-bold">Start your first chat</h2>
          <p className="max-w-sm text-xs text-muted-foreground">
            Give it a name, add a PDF or CSV, and ask questions about it.
          </p>
          {canEdit && (
            <Button size="sm" className="mt-3 gap-1 font-poppins text-xs" onClick={() => setIsNewCollectionOpen(true)}>
              <Plus className="h-3.5 w-3.5" />
              New chat
            </Button>
          )}
        </main>
      ) : (
      /* Main Two-Pane Workspace. Small screens stack it, with the chat first. */
      <main className="flex flex-1 flex-col gap-4 overflow-y-auto p-4 lg:flex-row lg:overflow-hidden">
        {/* Left Pane: Ingestion & Document Explorer (Fixed Width) */}
        <div className="order-2 lg:order-1 w-full lg:w-[400px] xl:w-[430px] flex flex-col gap-4 shrink-0 lg:overflow-y-auto">
          {canEdit && activeCollection && (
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
            collectionName={activeCollection?.name ?? ""}
            isReady={serverState === "ready" && activeCollection !== null}
            demoMode={demoMode}
          />
        </div>
      </main>
      )}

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
