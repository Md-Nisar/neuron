import { useRef, useState, type ComponentProps } from "react";

import { cn } from "@/lib/utils";

/**
 * A `<select>` whose choice acts at once. Some browsers change a closed list at every arrow key,
 * so a choice made with the keyboard waits for Enter, and leaving the list drops it.
 */
export function KeySafeSelect({
  value,
  hint,
  hintClassName,
  onChoose,
  ...props
}: Readonly<
  Omit<
    ComponentProps<"select">,
    "value" | "onChange" | "onKeyDown" | "onPointerDown" | "onBlur"
  > & {
    value: string;
    /** Shown while a choice waits, such as "Press Enter to save." */
    hint: string;
    hintClassName?: string;
    onChoose: (value: string) => void;
  }
>) {
  const byKey = useRef(false);
  const [waiting, setWaiting] = useState<string | null>(null);

  function choose(next: string): void {
    setWaiting(null);
    if (next !== value) onChoose(next);
  }

  return (
    <>
      <select
        {...props}
        value={waiting ?? value}
        onPointerDown={() => {
          byKey.current = false;
        }}
        onKeyDown={(event) => {
          // Enter also picks from an open list, which then reports the choice itself.
          byKey.current = event.key !== "Enter";
          if (event.key !== "Enter" || waiting === null) return;
          event.preventDefault();
          choose(waiting);
        }}
        onBlur={() => {
          setWaiting(null);
        }}
        onChange={(event) => {
          if (byKey.current) setWaiting(event.target.value);
          else choose(event.target.value);
        }}
      />
      <span
        role="status"
        className={cn("text-xs text-muted-foreground empty:hidden", hintClassName)}
      >
        {waiting !== null && waiting !== value && hint}
      </span>
    </>
  );
}
