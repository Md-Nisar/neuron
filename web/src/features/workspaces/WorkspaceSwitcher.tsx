import { useEffect, useRef } from "react";

import { KeySafeSelect } from "@/components/ui/key-safe-select";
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
  connectedData,
  focus,
  onSwitch,
}: Readonly<{
  workspaces: readonly Workspace[];
  current: Workspace | null;
  /** The person may ask about connected data, which works only in Personal (ADR 0023). */
  connectedData: boolean;
  /** Take focus when shown: the one just used was replaced with the rest of the page. */
  focus: boolean;
  onSwitch: (next: Workspace | null) => void;
}>) {
  const select = useRef<HTMLSelectElement>(null);
  useEffect(() => {
    if (focus) select.current?.focus();
  }, [focus]);

  return (
    <div className="px-4 pb-3">
      <label className="flex flex-wrap items-center gap-2">
        <span className="sr-only">Workspace</span>
        <KeySafeSelect
          ref={select}
          className={cn(SELECT, "min-w-0 flex-1 truncate text-foreground")}
          value={current?.workspace_id ?? ""}
          hint="Press Enter to switch."
          hintClassName="w-full"
          onChoose={(id) => {
            onSwitch(workspaces.find((place) => place.workspace_id === id) ?? null);
          }}
        >
          <option value="">Personal</option>
          {workspaces.map((place) => (
            <option key={place.workspace_id} value={place.workspace_id}>
              {displaySafe(place.name)}
            </option>
          ))}
        </KeySafeSelect>
      </label>
      {connectedData && (
        <p className="pt-1.5 text-xs text-muted-foreground">
          {current === null
            ? "Connected data works here. Company documents are in the company's workspace."
            : "Company documents work here. Connected data works only in Personal."}
        </p>
      )}
    </div>
  );
}
