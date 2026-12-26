/** Read server-sent events from a fetch response. EventSource cannot send a sign-in token. */
export async function* readEvents(response: Response): AsyncGenerator<{ event: string; data: string }> {
  const reader = response.body?.getReader();
  if (!reader) throw new Error("No response body stream");
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) return;

      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.replace(/\r\n/g, "\n").split("\n\n");
      buffer = blocks.pop() || "";

      for (const block of blocks) {
        let event = "message";
        let data = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) event = line.slice("event:".length).trim();
          else if (line.startsWith("data:")) data = line.slice("data:".length).trim();
        }
        if (data) yield { event, data };
      }
    }
  } finally {
    // Also runs when the caller stops early, and then closes the connection
    reader.cancel().catch(() => {});
  }
}
