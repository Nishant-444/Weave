import React from "react";
import { Layers, MessagesSquare, Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Collection } from "@/types";

interface HeaderProps {
  collections: Collection[];
  activeCollection: Collection | null;
  onSelectCollection: (col: Collection) => void;
  onOpenNewCollection: () => void;
  onClearChat: () => void;
  canClearChat: boolean;
  canEdit: boolean;
  account?: React.ReactNode; // the account menu, or the sign-in buttons
}


export const Header: React.FC<HeaderProps> = ({
  collections,
  activeCollection,
  onSelectCollection,
  onOpenNewCollection,
  onClearChat,
  canClearChat,
  canEdit,
  account,
}) => {
  return (
    <header className="sticky top-0 z-30 w-full border-b border-border bg-background/95 backdrop-blur supports-[backdrop-filter]:bg-background/80">
      <div className="flex min-h-14 w-full flex-wrap items-center justify-between gap-x-3 gap-y-2 px-4 py-2 sm:px-6">
        {/* Brand */}
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
            <Layers className="h-4 w-4" />
          </div>
          <div className="flex items-center gap-2">
            <span className="font-poppins text-lg font-bold tracking-tight text-foreground">
              Weave
            </span>
            <Badge variant="outline" className="text-[10px] font-medium text-muted-foreground px-1.5 py-0">
              v1.0
            </Badge>

          </div>
        </div>

        {/* Center: Chat Switcher */}
        <div className="flex min-w-0 items-center gap-2">
          {collections.length > 0 && (
            <div className="flex min-w-0 items-center gap-1.5 rounded-lg border border-border bg-card px-2.5 py-1 text-xs text-muted-foreground shadow-sm">
              <MessagesSquare className="h-3.5 w-3.5 shrink-0 text-foreground" />
              <span className="hidden font-medium text-foreground sm:inline">Chats:</span>
              <select
                aria-label="Chats"
                value={activeCollection?.id || ""}
                onChange={(e) => {
                  const selected = collections.find((c) => c.id === e.target.value);
                  if (selected) onSelectCollection(selected);
                }}
                className="min-w-0 max-w-40 truncate bg-transparent font-medium text-foreground outline-none cursor-pointer hover:underline"
              >
                {!activeCollection && (
                  <option value="" disabled>
                    Choose a chat
                  </option>
                )}
                {[
                  { label: "Your chats", items: collections.filter((c) => !c.is_sample) },
                  { label: "Sample", items: collections.filter((c) => c.is_sample) },
                ].map(({ label, items }) =>
                  items.length === 0 ? null : (
                    <optgroup key={label} label={label} className="bg-popover text-popover-foreground">
                      {items.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                        </option>
                      ))}
                    </optgroup>
                  )
                )}
              </select>
            </div>
          )}

          {canEdit && (
            <Button
              variant="outline"
              size="sm"
              onClick={onOpenNewCollection}
              className="h-8 gap-1 text-xs font-poppins"
            >
              <Plus className="h-3.5 w-3.5" />
              New chat
            </Button>
          )}
        </div>

        {/* Right Actions */}
        <div className="flex items-center gap-3">
          {activeCollection && (
            <Button
              variant="ghost"
              size="sm"
              onClick={onClearChat}
              disabled={!canClearChat}
              className="h-8 text-xs text-muted-foreground hover:text-foreground gap-1.5"
              title="Clear Chat History"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Clear
            </Button>
          )}
          {account}
        </div>
      </div>
    </header>
  );
};
