import { ReactNode, useCallback, useState, useEffect, useRef } from "react";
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
    loadedDocuments && loadedDocuments.collectionId === activeCollection?.id ? loadedDocuments.items : [];
  const isProcessing = documents.some((doc) => doc.status === "processing");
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

  /** Show why something failed: in the first view, as a reason to sign up, or as an alert. */
  const showError = (err: any, fallback: string) => {
    const message = err instanceof ApiError ? err.message : fallback;
    if (err instanceof ApiError && err.code === "guest_expired") return; // the page starts again
    if (isVisitor && err instanceof ApiError && SIGN_UP_CODES.includes(err.code ?? "")) setSignUpMessage(message);
    else if (isVisitor && !activeCollection) setStartError(message);
    else alert(message);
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

    if (isVisitor) {
      // Checked here first, because the server stops reading a large file and the browser then shows no reason
      let problem = null;
      if (!/\.(pdf|csv)$/i.test(file.name)) problem = "Please choose a PDF or CSV file.";
      else if (file.size > GUEST_UPLOAD_MB * 1024 * 1024)
        problem = `The file is too large. Without an account, the limit is ${GUEST_UPLOAD_MB} MB.`;
      if (problem) {
        showError(new ApiError(problem), problem);
        return;
      }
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

      if (!res.ok) throw await errorFrom(res, "Failed to upload document");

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
      showError(err, "Failed to upload document");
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
      if (e instanceof ApiError) showError(e, e.message);
    }
  };

  // 5. Create Collection Handler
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

  // 6. Clear Chat Handler
  const handleClearChat = async () => {
    if (!confirm("Delete all messages in this chat? Your documents are kept.")) return;
    try {
      await chat.clear();
    } catch (err: any) {
      alert(err.message);
    }
  };

  const handleNewChat = () => {
    if (!isVisitor) setIsNewCollectionOpen(true);
    // A visitor who has only used the sample can still try their own file
    else if (trial?.uploads_left && !collections?.some((c) => !c.is_sample)) setActiveCollection(null);
    else askToSignUp();
  };

  return (
    <div className="flex h-screen w-screen flex-col bg-background text-foreground overflow-hidden font-sans">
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
        <main className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center">
          <div className="mb-1 flex h-12 w-12 items-center justify-center rounded-2xl bg-secondary">
            <MessagesSquare className="h-6 w-6" />
          </div>
          <h2 className="font-poppins text-lg font-bold">Start your first chat</h2>
          <p className="max-w-sm text-xs text-muted-foreground">
            Give it a name, add a PDF or CSV, and ask questions about it.
          </p>
          {isReady && (
            <Button size="sm" className="mt-3 gap-1 font-poppins text-xs" onClick={() => setIsNewCollectionOpen(true)}>
              <Plus className="h-3.5 w-3.5" />
              New chat
            </Button>
          )}
          {collections.some((c) => c.is_sample) && (
            <p className="mt-2 text-xs text-muted-foreground">
              No file handy?{" "}
              <button type="button" className="font-medium text-foreground underline underline-offset-2" onClick={handleOpenSample}>
                Use our sample
              </button>
            </p>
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
              onBlocked={trial?.uploads_left === 0 ? askToSignUp : undefined}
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
            messages={chat.messages}
            isLoading={chat.isLoading}
            loadFailed={chat.loadFailed}
            onReload={chat.reload}
            onSendMessage={chat.send}
            onOpenCitation={setSelectedCitation}
            isStreaming={chat.isStreaming}
            collectionName={activeCollection?.name ?? ""}
            isReady={isReady && activeCollection !== null && !chat.isLoading && !chat.loadFailed}
            isSample={activeCollection?.is_sample ?? false}
            isWaitingForFile={isProcessing && !documents.some((doc) => doc.status === "completed")}
            questionsLeft={trial?.questions_left ?? null}
            onBlocked={trial?.questions_left === 0 ? askToSignUp : undefined}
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
      {isVisitor && <SignUpPrompt message={signUpMessage} onClose={() => setSignUpMessage(null)} />}
    </div>
  );
}
