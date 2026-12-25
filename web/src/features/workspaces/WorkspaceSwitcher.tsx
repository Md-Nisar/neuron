import { Building2 } from "lucide-react";
import { useEffect, useRef } from "react";

import { displaySafe } from "@/features/chat/displaySafe";
import { SELECT } from "@/features/knowledge/BaseDialogs";
import { cn } from "@/lib/utils";

import type { Workspace } from "./api";

/** Shows where the person is working and lets them change it. */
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
  return (
    <label className="flex items-center gap-2 px-4 pb-3">
      <Building2 aria-hidden="true" className="size-4 shrink-0" />
      <span className="sr-only">Workspace</span>
      <select
        ref={select}
        className={cn(SELECT, "min-w-0 flex-1 truncate text-foreground")}
        value={current?.workspace_id ?? ""}
        onChange={(event) => {
          const id = event.target.value;
          onSwitch(workspaces.find((place) => place.workspace_id === id) ?? null);
        }}
      >
        <option value="">Personal</option>
        {workspaces.map((place) => (
          <option key={place.workspace_id} value={place.workspace_id}>
            {displaySafe(place.name)}
          </option>
        ))}
      </select>
    </label>
  );
}
