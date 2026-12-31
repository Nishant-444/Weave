import { ReactNode, useCallback, useState, useEffect, useRef } from "react";
import { AlertCircle, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Header } from "@/components/Header";
import { IngestionZone } from "@/components/IngestionZone";
import { DocumentList } from "@/components/DocumentList";
import { ChatPanel } from "@/components/ChatPanel";
import { Confirmation, ConfirmDialog } from "@/components/ConfirmDialog";
import { InsightCards } from "@/components/InsightCards";
import { CitationModal } from "@/components/CitationModal";
import { DocumentInspectorModal } from "@/components/DocumentInspectorModal";
import { NewCollectionModal } from "@/components/NewCollectionModal";
import { ServerNotice } from "@/components/ServerNotice";
import { GuestStart } from "@/components/GuestStart";
import { SignUpPrompt } from "@/components/SignUpPrompt";
import {
  Collection,
  DocumentItem,
  Citation,
  Insight,
  JobProgressEvent,
} from "@/types";
import { ApiError, apiFetch, errorFrom, setServerHandler } from "@/lib/api";
import { Claim, ensureGuest, GUEST_UPLOAD_MB, GuestStatus, guestToken } from "@/lib/guest";
import { useChat } from "@/hooks/useChat";
import { waitForServer } from "@/lib/health";
import { readEvents } from "@/lib/sse";
import { cn } from "@/lib/utils";

const WAKING_NOTICE_DELAY_MS = 2_500; // an awake server answers sooner, so no notice flashes up
const DOCUMENTS_RELOAD_MS = 5_000;
const SIGN_UP_MESSAGE = "Sign up free to keep this chat and ask more.";
const SIGN_UP_CODES = ["guest_questions", "guest_upload", "sign_up"]; // refused, but an account would allow it

interface AppProps {
  account?: ReactNode;
  isVisitor?: boolean; // nobody is signed in, so this is the trial
  notice?: string | null; // shown to a visitor before they start
  claim?: Claim | null; // the trial that has just been moved to this account
}

export function App({ account, isVisitor = false, notice = null, claim = null }: AppProps) {
  // Stops every running request when the app closes, such as after signing out. This effect must stay first:
  // React's strict mode closes and reopens the app, and the effects below need the new controller.
  const lifetime = useRef(new AbortController());
  useEffect(() => {
    lifetime.current = new AbortController();
    return () => lifetime.current.abort();
  }, []);
  const request = (endpoint: string, init: RequestInit = {}) =>
    apiFetch(endpoint, { signal: lifetime.current.signal, ...init });

  // Server State
  const [serverState, setServerState] = useState<"connecting" | "waking" | "ready" | "unavailable">("connecting");
  const [connectAttempt, setConnectAttempt] = useState(0);


  // State
  const [collections, setCollections] = useState<Collection[] | null>(null); // null until loaded
  const [activeCollection, setActiveCollection] = useState<Collection | null>(null);
  const isReady = serverState === "ready";
  const canEdit = isReady && !activeCollection?.is_sample; // the documents of the chat on screen
  const [loadedDocuments, setLoadedDocuments] = useState<{ collectionId: string; items: DocumentItem[] } | null>(null);
  const documents =
    loadedDocuments && loadedDocuments.collectionId === activeCollection?.id ? loadedDocuments.items : null;
  const isProcessing = !!documents?.some((doc) => doc.status === "processing");
  const [insights, setInsights] = useState<{ collectionId: string; items: Insight[] } | null>(null);

  // The trial. What is left is unknown until the server answers.
  const [trial, setTrial] = useState<GuestStatus | null>(null);
  const [isReturning] = useState(() => isVisitor && guestToken() !== null); // their chat is loading
  const [startError, setStartError] = useState<string | null>(null);
  const [isOpeningSample, setIsOpeningSample] = useState(false);
  const [signUpMessage, setSignUpMessage] = useState<string | null>(null);
  const askToSignUp = () => setSignUpMessage(SIGN_UP_MESSAGE);
  const handleRefused = (code: string, message: string) => {
    if (isVisitor && SIGN_UP_CODES.includes(code)) setSignUpMessage(message);
  };

  const chat = useChat(activeCollection?.id, handleRefused);

  // Lets slow responses check that their collection is still the one on screen
  const activeCollectionId = useRef<string | undefined>(undefined);
  activeCollectionId.current = activeCollection?.id;
  const latestInsightsRequest = useRef(0);

  // Ingestion State
  const [activeJob, setActiveJob] = useState<JobProgressEvent | null>(null);
  const [isUploading, setIsUploading] = useState(false);

  // Modals
  const [selectedCitation, setSelectedCitation] = useState<Citation | null>(null);
  const [inspecting, setInspecting] = useState<{ document: DocumentItem; page?: number } | null>(null);
  const [isNewCollectionOpen, setIsNewCollectionOpen] = useState(false);
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null);
  const [problem, setProblem] = useState<string | null>(null); // something that failed, until it is closed

  // Small screens show one of the two panes
  const [pane, setPane] = useState<"chat" | "documents">("chat");
  useEffect(() => setPane("chat"), [activeCollection?.id]);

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

      setServerState("ready");
      if (!isVisitor || guestToken()) fetchCollections();
    });

    return () => {
      clearTimeout(noticeTimer);
      controller.abort();
    };
  }, [connectAttempt]);

  // Later: the server fell asleep while the page was open. Reads are repeated when it is back.
  useEffect(() => {
    setServerHandler(setServerState);
    return () => setServerHandler(null);
  }, []);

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

  // While a file is processed, reload the list. This works after a refresh too, when nothing follows the upload.
  const wasProcessing = useRef<string | null>(null);
  useEffect(() => {
    const collectionId = activeCollection?.id;
    if (!collectionId) return;
    if (!isProcessing) {
      if (wasProcessing.current === collectionId) {
        fetchInsights(collectionId);
        fetchTrial(); // a failed upload is given back
      }
      wasProcessing.current = null;
      return;
    }
    wasProcessing.current = collectionId;
    if (!isReady) return; // every request would wait for the server
    const timer = setInterval(() => fetchDocuments(collectionId), DOCUMENTS_RELOAD_MS);
    return () => clearInterval(timer);
  }, [isProcessing, activeCollection?.id, isReady]);

  const fetchTrial = useCallback(async () => {
    if (!isVisitor || !guestToken()) return;
    try {
      const res = await apiFetch("/guest", { signal: lifetime.current.signal });
      if (res.ok) setTrial(await res.json());
    } catch {
      // The server still checks the limits
    }
  }, [isVisitor]);

  // At the start of a trial, and after every answer
  useEffect(() => {
    if (isReady && collections && !chat.isStreaming) fetchTrial();
  }, [isReady, collections, chat.isStreaming, fetchTrial]);

  /** Load the chats, and open the one with openId, or keep the current one, or choose one. */
  const fetchCollections = async (openId?: string) => {
    const { signal } = lifetime.current;
    try {
      const res = await request("/collections");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: Collection[] = await res.json();
      setCollections(data);
      const sample = data.find((c) => c.is_sample);
      const claimed = claim && (data.find((c) => c.id === claim.collectionId) ?? sample);
      setActiveCollection((current) =>
        data.find((c) => c.id === (openId ?? current?.id)) ??
        claimed ??
        data.find((c) => !c.is_sample) ??
        (isVisitor ? sample : undefined) ?? // someone with an account starts their first chat instead
        null
      );
      return data;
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
        if (colId === activeCollectionId.current) setLoadedDocuments({ collectionId: colId, items: data });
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

  /** Show why something failed: in the first view, as a reason to sign up, or above the chat. */
  const showError = (err: any, fallback: string) => {
    const message = err instanceof ApiError ? err.message : fallback;
    if (err instanceof ApiError && err.code === "guest_expired") return; // the page starts again
    if (isVisitor && err instanceof ApiError && SIGN_UP_CODES.includes(err.code ?? "")) setSignUpMessage(message);
    else if (isVisitor && !activeCollection) setStartError(message);
    else setProblem(message);
  };

  const handleOpenSample = async () => {
    const { signal } = lifetime.current;
    setStartError(null);
    setIsOpeningSample(true);
    try {
      if (isVisitor) await ensureGuest();
      const sample = (collections ?? (await fetchCollections()))?.find((c) => c.is_sample);
      if (!signal.aborted) {
        if (sample) setActiveCollection(sample);
        else setStartError("The sample is not available right now.");
      }
    } catch (err) {
      if (!signal.aborted) showError(err, "The sample could not be opened. Please try again.");
    } finally {
      setIsOpeningSample(false);
    }
  };

  // 3. Upload File Handler
  const handleUploadFile = async (file: File) => {
    if (!activeCollection && !isVisitor) return;
    const { signal } = lifetime.current;
    setStartError(null);
    setProblem(null);

    // Checked here first, because the server stops reading a large file and the browser then shows no reason
    let refusal = null;
    if (!/\.(pdf|csv)$/i.test(file.name)) refusal = `“${file.name}” is not a PDF or CSV file.`;
    else if (isVisitor && file.size > GUEST_UPLOAD_MB * 1024 * 1024)
      refusal = `“${file.name}” is too large. Without an account, the limit is ${GUEST_UPLOAD_MB} MB.`;
    if (refusal) {
      showError(new ApiError(refusal), refusal);
      return;
    }
    setIsUploading(true);

    const formData = new FormData();
    formData.append("file", file);
    // A visitor's file always goes to their one chat, which the server creates
    if (!isVisitor && activeCollection) formData.append("collection_id", activeCollection.id);

    try {
      if (isVisitor) await ensureGuest();
      const res = await request("/upload", {
        method: "POST",
        body: formData,
      });

      if (!res.ok) throw await errorFrom(res, "The file could not be uploaded. Please try again.");

      const { job_id: jobId, collection_id: collectionId } = await res.json();
      if (isVisitor) await fetchCollections(collectionId);
      else fetchDocuments(collectionId);
      try {
        await followProgress(jobId);
      } catch (e) {
        // The file is still being processed, so this is not a failed upload
        if (!signal.aborted) console.error("Upload progress stopped early:", e);
      }
      if (signal.aborted) return;
      setIsUploading(false);
      fetchDocuments(collectionId);
      fetchInsights(collectionId);
    } catch (err) {
      if (signal.aborted) return;
      console.error("Upload error:", err);
      setIsUploading(false);
      fetchTrial();
      showError(err, "The file could not be uploaded. Please try again.");
    }
  };

  /** Upload files one after another, all to the chat that is on screen now. */
  const handleUploadFiles = async (files: File[]) => {
    const { signal } = lifetime.current;
    for (const file of files) {
      if (signal.aborted) return;
      await handleUploadFile(file);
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

  // 4. Delete Document Handler
  const deleteDocument = async (doc: DocumentItem) => {
    setProblem(null);
    try {
      const res = await request(`/document/${doc.id}`, { method: "DELETE" });
      if (!res.ok) throw await errorFrom(res, `“${doc.filename}” could not be deleted. Please try again.`);
      fetchDocuments(doc.collection_id);
      fetchInsights(doc.collection_id);
    } catch (e) {
      if (lifetime.current.signal.aborted) return;
      console.error("Failed to delete document:", e);
      showError(e, `“${doc.filename}” could not be deleted. Please try again.`);
    }
  };

  const handleDeleteDoc = (doc: DocumentItem) =>
    setConfirmation({
      title: "Delete this document?",
      message: `“${doc.filename}” will be removed from this chat, and new answers will not use it. This cannot be undone.`,
      action: "Delete document",
      onConfirm: () => deleteDocument(doc),
    });

  // 5. Create Collection Handler
  const handleCreateCollection = async (name: string) => {
    const res = await request("/collections", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });

    if (!res.ok) {
      throw await errorFrom(res, "The chat could not be created. Please try again.");
    }

    const newCol: Collection = await res.json();
    setCollections((prev) => [...(prev ?? []), newCol]);
    setActiveCollection(newCol);
  };

  // 6. Clear Chat Handler
  const handleClearChat = () =>
    setConfirmation({
      title: "Clear all messages?",
      message: "The questions and answers in this chat will be deleted. Your documents stay. This cannot be undone.",
      action: "Clear messages",
      onConfirm: async () => {
        setProblem(null);
        try {
          await chat.clear();
        } catch (err: any) {
          setProblem(err.message);
        }
      },
    });

  const handleNewChat = () => {
    if (!isVisitor) setIsNewCollectionOpen(true);
    // A visitor who has only used the sample can still try their own file
    else if (trial?.uploads_left && !collections?.some((c) => !c.is_sample)) setActiveCollection(null);
    else askToSignUp();
  };

  const citedDocument =
    selectedCitation && documents?.find((d) => d.id === selectedCitation.document_id && d.status === "completed");
  const hasNoDocuments = documents?.length === 0;

  return (
    <div className="flex h-dvh w-full flex-col bg-background text-foreground overflow-hidden font-sans">
      {/* Top Navbar */}
      <Header
        collections={collections ?? []}
        activeCollection={activeCollection}
        onSelectCollection={setActiveCollection}
        onOpenNewCollection={handleNewChat}
        onClearChat={handleClearChat}
        canClearChat={isReady && chat.messages.length > 0 && !chat.isLoading && !chat.isStreaming}
        canEdit={isReady && (!isVisitor || activeCollection !== null)}
        account={account}
      />

      {(serverState === "waking" || serverState === "unavailable") && (
        <ServerNotice state={serverState} onRetry={retryConnection} />
      )}

      {problem && (
        <div
          role="alert"
          className="flex shrink-0 items-center gap-2 border-b border-destructive/30 bg-destructive/5 px-3 py-1.5 text-sm sm:px-4"
        >
          <AlertCircle aria-hidden className="h-4 w-4 shrink-0 text-destructive" />
          <span className="min-w-0 flex-1 break-words">{problem}</span>
          <Button variant="ghost" size="icon" aria-label="Dismiss" onClick={() => setProblem(null)}>
            <X className="h-4 w-4" />
          </Button>
        </div>
      )}

      {isVisitor && !activeCollection && (!isReturning || collections) ? (
        <GuestStart
          notice={guestToken() ? null : notice} // not about a new trial
          error={startError}
          isBusy={isUploading || isOpeningSample}
          isReady={isReady}
          onUploadFile={handleUploadFile}
          onOpenSample={handleOpenSample}
        />
      ) : collections && !activeCollection ? (
        <main className="flex flex-1 flex-col items-center justify-center p-6 text-center">
          <h1 className="font-poppins text-xl font-semibold">Start your first chat</h1>
          <p className="mt-1 max-w-sm text-sm text-muted-foreground">
            Give it a name, add a PDF or CSV, and ask questions about it.
          </p>
          {isReady && (
            <div className="mt-5 flex flex-wrap justify-center gap-2">
              <Button className="gap-1.5" onClick={() => setIsNewCollectionOpen(true)}>
                <Plus aria-hidden className="h-4 w-4" />
                New chat
              </Button>
              {collections.some((c) => c.is_sample) && (
                <Button variant="outline" onClick={handleOpenSample}>
                  Try it with our sample
                </Button>
              )}
            </div>
          )}
        </main>
      ) : (
        /* Two panes side by side. Small screens show one at a time. */
        <main className="flex min-h-0 flex-1 flex-col gap-3 p-3 lg:flex-row lg:gap-4 lg:p-4">
          <h1 className="sr-only">{activeCollection?.name ?? "Weave"}</h1>
          <div role="group" aria-label="View" className="grid shrink-0 grid-cols-2 gap-1 rounded-lg bg-secondary p-1 lg:hidden">
            {(["chat", "documents"] as const).map((name) => (
              <button
                key={name}
                type="button"
                aria-pressed={pane === name}
                onClick={() => setPane(name)}
                className={cn(
                  "min-h-10 rounded-md text-sm font-medium transition-colors",
                  pane === name ? "bg-card text-foreground shadow-sm" : "text-muted-foreground"
                )}
              >
                {name === "chat" ? "Chat" : `Documents${documents?.length ? ` (${documents.length})` : ""}`}
              </button>
            ))}
          </div>

          {/* Left: the documents of this chat */}
          <div
            className={cn(
              "min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-0.5 lg:flex lg:w-[320px] lg:flex-none lg:overflow-visible lg:p-0 xl:w-[360px]",
              pane === "documents" ? "flex" : "hidden"
            )}
          >
            {/* An empty chat asks for a file in its middle instead, which small screens do not show here */}
            {canEdit && activeCollection && (
              <div className={cn(hasNoDocuments && !isUploading && "lg:hidden")}>
                <IngestionZone
                  onUploadFiles={handleUploadFiles}
                  activeJob={activeJob}
                  isUploading={isUploading}
                  onBlocked={trial?.uploads_left === 0 ? askToSignUp : undefined}
                />
              </div>
            )}
            <DocumentList
              documents={documents}
              onInspectDoc={(document) => setInspecting({ document })}
              onDeleteDoc={handleDeleteDoc}
              canEdit={canEdit}
            />
          </div>

          {/* Right: the chat */}
          <div className={cn("min-h-0 min-w-0 flex-1 flex-col gap-3 lg:flex", pane === "chat" ? "flex" : "hidden")}>
            <InsightCards
              insights={insights && insights.collectionId === activeCollection?.id ? insights.items : []}
              onOpen={setSelectedCitation}
            />
            <ChatPanel
              messages={chat.messages}
              isLoading={chat.isLoading}
              loadFailed={chat.loadFailed}
              onReload={chat.reload}
              onSendMessage={chat.send}
              onOpenCitation={setSelectedCitation}
              isStreaming={chat.isStreaming}
              isReady={isReady && activeCollection !== null && !chat.isLoading && !chat.loadFailed}
              isSample={activeCollection?.is_sample ?? false}
              documents={documents}
              isUploading={isUploading}
              onUploadFiles={trial?.uploads_left === 0 ? askToSignUp : handleUploadFiles}
              questionsLeft={trial?.questions_left ?? null}
              onBlocked={trial?.questions_left === 0 ? askToSignUp : undefined}
            />
          </div>
        </main>
      )}

      {/* Modals & Drawers */}
      {selectedCitation && (
        <CitationModal
          citation={selectedCitation}
          onClose={() => setSelectedCitation(null)}
          onOpenDocument={
            citedDocument
              ? () => {
                  setSelectedCitation(null);
                  setInspecting({ document: citedDocument, page: selectedCitation.page_num ?? undefined });
                }
              : undefined
          }
        />
      )}
      {inspecting && (
        <DocumentInspectorModal
          key={inspecting.document.id}
          document={inspecting.document}
          page={inspecting.page}
          onClose={() => setInspecting(null)}
        />
      )}
      {isNewCollectionOpen && (
        <NewCollectionModal onClose={() => setIsNewCollectionOpen(false)} onCreateCollection={handleCreateCollection} />
      )}
      {confirmation && <ConfirmDialog confirmation={confirmation} onClose={() => setConfirmation(null)} />}
      {isVisitor && <SignUpPrompt message={signUpMessage} onClose={() => setSignUpMessage(null)} />}
    </div>
  );
}
