import { TriangleAlert } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { displaySafe } from "@/features/chat/displaySafe";
import type { DataDeps } from "@/features/data/api";

import { deleteWorkspace, type Workspace } from "./api";
import { workspaceErrorText } from "./messages";

/** For owners: close the company for everyone, and delete it 30 days later. */
export function DeleteSection({
  deps,
  workspace,
  onDeleted,
}: Readonly<{ deps: DataDeps; workspace: Workspace; onDeleted: () => void }>) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const shown = displaySafe(workspace.name);
  const armed = typed.trim() === shown.trim();

  async function remove(): Promise<void> {
    if (!armed || busy) return;
    setBusy(true);
    setError(null);
    try {
      // The stored name: what is shown marks hidden characters.
      await deleteWorkspace(deps, workspace.name);
      onDeleted();
    } catch (failure) {
      setError(workspaceErrorText(failure));
      setBusy(false);
    }
  }

  return (
    <Card asSection aria-labelledby="delete-heading" className="gap-4 border-destructive/40">
      <CardHeader>
        <h2 id="delete-heading" className="flex items-center gap-2 font-semibold text-destructive">
          <TriangleAlert aria-hidden="true" className="size-4" />
          Delete this company
        </h2>
        <CardDescription>
          It closes at once for everyone, you included. After 30 days, everything in it is deleted:
          its people&apos;s chats, memories and all knowledge bases with their files. Until then,
          only the operator of this service can bring it back. Personal workspaces stay as they are.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <label htmlFor="delete-confirm" className="block text-sm">
          Type <strong className="font-mono">{shown}</strong> to confirm
        </label>
        <div className="mt-2 flex flex-col gap-2 sm:flex-row">
          <Input
            id="delete-confirm"
            type="text"
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            value={typed}
            onChange={(event) => {
              setTyped(event.target.value);
            }}
          />
          <Button
            type="button"
            variant="destructive"
            className="shrink-0"
            disabled={!armed || busy}
            onClick={() => void remove()}
          >
            {busy ? "Closing…" : "Delete this company"}
          </Button>
        </div>
        {error !== null && (
          <p role="alert" className="mt-2 text-sm text-destructive">
            {error}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
