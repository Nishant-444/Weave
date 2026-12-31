import { ReactNode } from "react";
import { Eraser, Layers, MessagesSquare, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Collection } from "@/types";

interface HeaderProps {
  collections: Collection[];
  activeCollection: Collection | null;
  onSelectCollection: (col: Collection) => void;
  onOpenNewCollection: () => void;
  onClearChat: () => void;
  canClearChat: boolean;
  canEdit: boolean;
  account?: ReactNode; // the account menu, or the sign-in buttons
}

export function Header({
  collections,
  activeCollection,
  onSelectCollection,
  onOpenNewCollection,
  onClearChat,
  canClearChat,
  canEdit,
  account,
}: HeaderProps) {
  const groups = [
    { label: "Your chats", items: collections.filter((c) => !c.is_sample) },
    { label: "Sample", items: collections.filter((c) => c.is_sample) },
  ];
  const hasSwitcher = collections.length > 0 || canEdit;

  return (
    <header className="z-30 w-full shrink-0 border-b border-border bg-background">
      <div className="flex min-h-14 w-full flex-wrap items-center gap-x-4 gap-y-2 px-3 py-2 sm:px-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary text-primary-foreground">
            <Layers aria-hidden className="h-4 w-4" />
          </div>
          <span className="font-poppins text-lg font-bold tracking-tight">Weave</span>
        </div>

        {/* The chats. On phones they have a row of their own. */}
        {hasSwitcher && (
          <div className="order-last flex w-full min-w-0 items-center gap-2 md:order-none md:w-auto">
            {collections.length > 0 && (
              <div className="flex h-10 min-w-0 flex-1 items-center gap-2 rounded-md border border-input bg-card pl-2.5 focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-ring md:h-9 md:w-72 md:flex-none">
                <MessagesSquare aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />
                <select
                  aria-label="Chat"
                  value={activeCollection?.id || ""}
                  onChange={(e) => {
                    const selected = collections.find((c) => c.id === e.target.value);
                    if (selected) onSelectCollection(selected);
                  }}
                  className="h-full min-w-0 flex-1 cursor-pointer truncate bg-transparent pr-2 text-base font-medium outline-none md:text-sm"
                >
                  {!activeCollection && (
                    <option value="" disabled>
                      Choose a chat
                    </option>
                  )}
                  {groups.map(({ label, items }) =>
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
              <Button variant="outline" onClick={onOpenNewCollection} className="h-10 shrink-0 gap-1.5 px-3 md:h-9">
                <Plus aria-hidden className="h-4 w-4" />
                New chat
              </Button>
            )}
          </div>
        )}

        <div className="ml-auto flex items-center gap-2">
          {canClearChat && (
            <Button variant="ghost" onClick={onClearChat} className="gap-1.5 px-2.5 text-muted-foreground">
              <Eraser aria-hidden className="h-4 w-4" />
              Clear messages
            </Button>
          )}
          {account}
        </div>
      </div>
    </header>
  );
}
