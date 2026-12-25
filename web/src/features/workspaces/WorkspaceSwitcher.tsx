import { Building2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { displaySafe } from "@/features/chat/displaySafe";
import { SELECT } from "@/features/knowledge/BaseDialogs";
import { cn } from "@/lib/utils";

import type { Workspace } from "./api";

/**
 * Shows where the person is working and lets them change it. In a closed list some browsers choose
 * at every arrow key, and switching drops the chat on screen: a choice made so waits for Enter.
 */
export function WorkspaceSwitcher({
  workspaces,
  current,
  focus,
  onSwitch,
}: Readonly<{
  workspaces: readonly Workspace[];
  current: Workspace | null;
  /** Take focus when shown: the one just used was replaced with the rest of the page. */
  focus: boolean;
  onSwitch: (next: Workspace | null) => void;
}>) {
  const select = useRef<HTMLSelectElement>(null);
  useEffect(() => {
    if (focus) select.current?.focus();
  }, [focus]);
  const byKey = useRef(false);
  const [waiting, setWaiting] = useState<string | null>(null);

  function choose(id: string): void {
    setWaiting(null);
    if (id !== (current?.workspace_id ?? ""))
      onSwitch(workspaces.find((place) => place.workspace_id === id) ?? null);
  }

  return (
    <label className="flex flex-wrap items-center gap-2 px-4 pb-3">
      <Building2 aria-hidden="true" className="size-4 shrink-0" />
      <span className="sr-only">Workspace</span>
      <select
        ref={select}
        className={cn(SELECT, "min-w-0 flex-1 truncate text-foreground")}
        value={waiting ?? current?.workspace_id ?? ""}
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
      >
        <option value="">Personal</option>
        {workspaces.map((place) => (
          <option key={place.workspace_id} value={place.workspace_id}>
            {displaySafe(place.name)}
          </option>
        ))}
      </select>
      <span role="status" className="w-full text-xs text-muted-foreground empty:hidden">
        {waiting !== null && waiting !== (current?.workspace_id ?? "") && "Press Enter to switch."}
      </span>
    </label>
  );
}
