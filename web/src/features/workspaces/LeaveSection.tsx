import { LogOut } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import type { DataDeps } from "@/features/data/api";

import { leaveWorkspace } from "./api";
import { workspaceErrorText } from "./messages";

/** The way out of a company, for everyone in it. */
export function LeaveSection({ deps, onLeft }: Readonly<{ deps: DataDeps; onLeft: () => void }>) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function leave(): Promise<void> {
    setBusy(true);
    try {
      await leaveWorkspace(deps);
      onLeft();
    } catch (failure) {
      setError(workspaceErrorText(failure));
      setBusy(false);
    }
  }

  return (
    <Card asSection aria-labelledby="leave-heading" className="gap-4">
      <CardHeader>
        <h2 id="leave-heading" className="flex items-center gap-2 font-semibold">
          <LogOut aria-hidden="true" className="size-4 text-muted-foreground" />
          Leave this company
        </h2>
        <CardDescription>
          You lose access at once. Your personal workspace stays as it is.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <p role="status" className="text-sm empty:hidden">
          {confirming &&
            "Knowledge bases you shared here pass to an owner, and documents you added to a colleague's stay with the company. Your private chats, memories and unshared knowledge bases here are deleted after 30 days, unless you come back."}
        </p>
        {error !== null && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <div className="flex gap-2">
          <Button
            type="button"
            variant={confirming ? "destructive" : "outline"}
            size="sm"
            disabled={busy}
            onClick={() => {
              if (confirming) void leave();
              else setConfirming(true);
            }}
          >
            {confirming ? "Confirm leaving" : "Leave company"}
          </Button>
          {confirming && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={busy}
              onClick={(event) => {
                // This button is about to go: keep focus on the one before it.
                (event.currentTarget.previousElementSibling as HTMLElement | null)?.focus();
                setConfirming(false);
              }}
            >
              Cancel
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
