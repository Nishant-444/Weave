import { useEffect, useRef, useState } from "react";
import { ChatMessage, Citation, SavedMessage } from "@/types";
import { ApiError, apiFetch, errorFrom, NOT_SENT } from "@/lib/api";
import { readEvents } from "@/lib/sse";

interface Chat {
  collectionId: string;
  messages: ChatMessage[];
  status: "loading" | "ready" | "failed";
}

const sqlOf = (citations: Citation[]) => citations.find((c) => c.type === "sql_query")?.sql_query || null;

const fromSaved = (saved: SavedMessage): ChatMessage => ({
  id: saved.id,
  role: saved.role,
  content: saved.content,
  route: saved.route ?? undefined,
  routeReason: saved.route_reason ?? undefined,
  searchedFor: saved.searched_for ?? undefined,
  citations: saved.citations,
  sqlQuery: sqlOf(saved.citations),
  timestamp: saved.created_at,
});

/**
 * The saved chat of one collection. Changing the collection, or closing the page, stops its running requests.
 * onRefused gets the code and message when the server refuses a question.
 */
export function useChat(collectionId: string | undefined, onRefused: (code: string, message: string) => void) {
  const [chat, setChat] = useState<Chat | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const session = useRef(new AbortController()); // one for each time a chat is opened

  useEffect(() => {
    if (!collectionId) return;
    const controller = new AbortController();
    const { signal } = controller;
    session.current = controller;
    setChat({ collectionId, messages: [], status: "loading" });

    const load = async () => {
      try {
        const res = await apiFetch(`/collections/${collectionId}/messages`, { signal });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const saved: SavedMessage[] = await res.json();
        if (!signal.aborted) setChat({ collectionId, messages: saved.map(fromSaved), status: "ready" });
      } catch (e) {
        if (signal.aborted) return;
        console.error("Failed to load the chat:", e);
        setChat({ collectionId, messages: [], status: "failed" });
      }
    };
    load();
    return () => controller.abort();
  }, [collectionId, loadAttempt]);

  // Just after a change of collection, the state still holds the previous chat
  const current = chat && chat.collectionId === collectionId ? chat : null;
  const messages = current?.messages ?? [];
  const isLoading = collectionId !== undefined && (current === null || current.status === "loading");
  const isStreaming = messages.some((msg) => msg.isStreaming);

  /**
   * Ask a question, and show the answer as it arrives. Returns a message if the question was not sent.
   * When it is asked again, failedId is the failed answer, which the new one replaces.
   */
  const send = async (query: string, failedId?: string): Promise<string | undefined> => {
    if (current?.status !== "ready" || isStreaming) return;
    const { signal } = session.current;
    const now = new Date().toISOString();
    const questionId = crypto.randomUUID();
    const answerId = crypto.randomUUID();

    const updateMessages = (change: (messages: ChatMessage[]) => ChatMessage[]) => {
      if (!signal.aborted) setChat((prev) => prev && { ...prev, messages: change(prev.messages) });
    };
    const updateAnswer = (change: (answer: ChatMessage) => Partial<ChatMessage>) =>
      updateMessages((all) => all.map((msg) => (msg.id === answerId ? { ...msg, ...change(msg) } : msg)));

    let isComplete = false; // the sources come after the last word

    const failedAt = messages.findIndex((msg) => msg.id === failedId);
    const replaced = failedAt < 0 ? [] : messages.slice(failedAt - 1, failedAt + 1).map((msg) => msg.id);
    updateMessages((all) => [
      ...all.filter((msg) => !replaced.includes(msg.id)),
      { id: questionId, role: "user", content: query, timestamp: now },
      { id: answerId, role: "assistant", content: "", isStreaming: true, timestamp: now },
    ]);

    try {
      const response = await apiFetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query, collection_id: collectionId }),
        signal,
      });

      if (!response.ok) throw await errorFrom(response, "Chat request failed");

      for await (const { event, data } of readEvents(response)) {
        let parsed;
        try {
          parsed = JSON.parse(data);
        } catch {
          continue; // Ignore non-JSON raw strings
        }

        if (event === "routing") {
          updateAnswer(() => ({
            route: parsed.route,
            routeReason: parsed.reason,
            searchedFor: parsed.standalone_query !== query ? parsed.standalone_query : undefined,
          }));
        } else if (event === "token") {
          updateAnswer((answer) => ({ content: answer.content + parsed.token }));
        } else if (event === "citations") {
          const citations: Citation[] = parsed.citations || [];
          updateAnswer(() => ({ citations, sqlQuery: sqlOf(citations) }));
          isComplete = true;
        } else if (event === "error") {
          throw new Error(parsed.error || "An error occurred while generating the response.");
        } else if (event === "done") {
          updateAnswer(() => ({ isStreaming: false, unsaved: parsed.saved === false ? "failed" : undefined }));
          return;
        }
      }
      throw new Error("The answer was cut off. Please try again.");
    } catch (err: any) {
      if (signal.aborted) return;
      console.error("Chat error:", err);
      if (err.code === NOT_SENT) {
        updateMessages((all) => all.filter((msg) => msg.id !== questionId && msg.id !== answerId));
        return err.message;
      }
      if (isComplete) {
        updateAnswer(() => ({ isStreaming: false, unsaved: "unknown" }));
        return;
      }
      updateAnswer(() => ({
        content: err.message || "The answer could not be written.",
        isStreaming: false,
        isError: true,
        canRetry: !err.code, // a code means a limit, which would refuse it again
      }));
      if (err.code) onRefused(err.code, err.message);
    }
  };

  /** Delete every message of this chat. Throws a message to show when that fails. */
  const clear = async () => {
    if (current?.status !== "ready" || isStreaming) return;
    const { signal } = session.current;
    setChat({ ...current, status: "loading" }); // no question can be sent until this is finished
    try {
      const res = await apiFetch(`/collections/${current.collectionId}/messages`, { method: "DELETE", signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (!signal.aborted) setChat({ ...current, messages: [], status: "ready" });
    } catch (e) {
      if (signal.aborted) return;
      console.error("Failed to clear the chat:", e);
      setChat(current);
      throw e instanceof ApiError ? e : new Error("The chat could not be cleared. Please try again.");
    }
  };

  return {
    messages,
    isLoading,
    loadFailed: current?.status === "failed",
    reload: () => setLoadAttempt((attempt) => attempt + 1),
    isStreaming,
    send,
    clear,
  };
}
