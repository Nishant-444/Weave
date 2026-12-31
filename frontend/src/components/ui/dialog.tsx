import { ReactNode, RefObject, useId, useLayoutEffect, useRef } from "react"
import { X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

interface DialogProps {
  title: ReactNode
  description?: ReactNode
  icon?: ReactNode
  onClose: () => void
  initialFocus?: RefObject<HTMLElement> // the close button when it is left out
  className?: string
  children?: ReactNode
}

/**
 * A pop-up over the page, open for as long as it is rendered. The browser's own dialog keeps the focus inside,
 * closes on Escape, and gives the focus back to the button that opened it.
 */
export function Dialog({ title, description, icon, onClose, initialFocus, className, children }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()

  // A layout effect, because the focus can only be given back while the dialog is still on the page
  useLayoutEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    initialFocus?.current?.focus()
    return () => dialog?.close()
  }, [])

  return (
    <dialog
      ref={ref}
      aria-labelledby={`${id}-title`}
      aria-describedby={description ? `${id}-description` : undefined}
      onClose={() => {
        if (!ref.current?.open) onClose() // strict mode closes it and opens it again
      }}
      onMouseDown={(e) => {
        if (e.target === ref.current) onClose() // outside the box
      }}
      className={cn(
        "m-auto max-h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] max-w-xl rounded-xl border border-border bg-card p-0 text-left text-card-foreground shadow-2xl backdrop:bg-black/50",
        className
      )}
    >
      <div className="flex max-h-[calc(100dvh-2rem-2px)] flex-col gap-4 p-5 sm:p-6">
        <div className="flex items-start gap-3">
          {icon && (
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-secondary text-foreground">
              {icon}
            </div>
          )}
          <div className="min-w-0 flex-1">
            <h2 id={`${id}-title`} className="break-words font-poppins text-base font-semibold leading-snug">
              {title}
            </h2>
            {description && (
              <p id={`${id}-description`} className="mt-0.5 text-sm text-muted-foreground">
                {description}
              </p>
            )}
          </div>
          <Button variant="ghost" size="icon" aria-label="Close" onClick={onClose} className="-mr-2 -mt-1 shrink-0">
            <X className="h-4 w-4" />
          </Button>
        </div>
        {children}
      </div>
    </dialog>
  )
}
