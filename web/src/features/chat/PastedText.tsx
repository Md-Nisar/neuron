import { ChevronRight, ClipboardPaste, CornerDownLeft, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";

import { displaySafe } from "./displaySafe";
import { characterCount } from "./limits";

/** Text someone else may have written, shown apart from the user's request (ADR 0020). */
export function PastedText({
  text,
  onRemove,
  onMoveToMessage,
}: Readonly<{ text: string; onRemove?: () => void; onMoveToMessage?: () => void }>) {
  return (
    <Collapsible className="min-w-0 rounded-xl border bg-muted/50 text-sm text-foreground">
      <div className="flex flex-wrap items-center gap-1 p-1">
        <CollapsibleTrigger className="group flex min-w-0 flex-1 basis-56 items-center gap-2 rounded-lg px-2 py-1 text-left outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50">
          <ClipboardPaste aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
          <span className="font-medium whitespace-nowrap">Pasted text</span>
          <span className="truncate text-xs text-muted-foreground tabular-nums">
            {characterCount(text)} characters
          </span>
          <ChevronRight
            aria-hidden="true"
            className="size-4 shrink-0 text-muted-foreground transition-transform group-data-[state=open]:rotate-90"
          />
        </CollapsibleTrigger>
        {onMoveToMessage !== undefined && (
          <Button
            type="button"
            variant="ghost"
            size="xs"
            title="For text you wrote yourself"
            onClick={onMoveToMessage}
          >
            <CornerDownLeft aria-hidden="true" />
            Move to message
          </Button>
        )}
        {onRemove !== undefined && (
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            aria-label="Remove pasted text"
            title="Remove pasted text"
            onClick={onRemove}
          >
            <X />
          </Button>
        )}
      </div>
      <CollapsibleContent>
        <p className="max-h-60 overflow-y-auto border-t px-3 py-2 break-words whitespace-pre-wrap">
          {/* Hidden characters are marked; the no-break spaces emails are full of are not. */}
          {displaySafe(text.replaceAll("\u00a0", " "))}
        </p>
      </CollapsibleContent>
    </Collapsible>
  );
}
