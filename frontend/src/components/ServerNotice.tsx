import React from "react";
import { AlertCircle, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";

interface ServerNoticeProps {
  state: "waking" | "unavailable";
  onRetry: () => void;
}

export const ServerNotice: React.FC<ServerNoticeProps> = ({ state, onRetry }) => (
  <div
    role="status"
    className="flex shrink-0 flex-wrap items-center justify-center gap-2 border-b border-border bg-muted px-4 py-2 text-sm text-foreground"
  >
    {state === "waking" ? (
      <>
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        <span>Weave is waking up. This can take about a minute.</span>
      </>
    ) : (
      <>
        <AlertCircle className="h-3.5 w-3.5 text-destructive" />
        <span>Weave did not respond.</span>
        <Button variant="outline" size="sm" onClick={onRetry}>
          Try again
        </Button>
      </>
    )}
  </div>
);
