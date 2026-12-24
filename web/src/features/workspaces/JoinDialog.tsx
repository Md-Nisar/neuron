import { useState, type SubmitEvent } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import type { DataDeps } from "@/features/data/api";
import { ApiError } from "@/lib/request";

import { join, type Workspace } from "./api";
import { workspaceErrorText } from "./messages";

const BAD_NAME = "Use 1 to 100 visible characters, with a letter or number.";

/**
 * Shown when the page was opened with an invitation link. Nothing happens until the person
 * confirms: anyone can send a link, and the server names the company only once it is used.
 */
export function JoinDialog({
  deps,
  token,
  onJoined,
  onClose,
}: Readonly<{
  deps: DataDeps;
  token: string;
  onJoined: (workspace: Workspace) => void;
  onClose: () => void;
}>) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: SubmitEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (busy) return;
    if (name.trim() === "") {
      setError(BAD_NAME);
      return;
    }
    setBusy(true);
    try {
      onJoined(await join(deps, token, name.trim()));
    } catch (failure) {
      setError(
        failure instanceof ApiError && failure.kind === "invalid_request"
          ? BAD_NAME
          : workspaceErrorText(failure),
      );
      setBusy(false);
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Join a company</DialogTitle>
          <DialogDescription>
            You opened an invitation link. Join only if you were expecting it. What you do in the
            company is kept apart from your personal workspace, which stays as it is.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={(event) => void submit(event)} className="space-y-4" noValidate>
          <div className="space-y-1.5">
            <label className="block text-sm font-medium" htmlFor="join-name">
              Your name, as colleagues will see it
            </label>
            <Input
              id="join-name"
              autoFocus
              autoComplete="name"
              value={name}
              aria-invalid={error !== null}
              aria-describedby={error === null ? undefined : "join-error"}
              onChange={(event) => {
                setName(event.target.value);
              }}
            />
          </div>
          {error !== null && (
            <p id="join-error" role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
              Not now
            </Button>
            <Button type="submit" disabled={busy}>
              Join
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
