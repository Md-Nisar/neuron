import { dataErrorText } from "@/features/data/messages";
import { ApiError } from "@/lib/request";

import type { WorkspaceRole } from "./api";

export const ROLE_TEXT: Record<WorkspaceRole, { label: string; detail: string }> = {
  owner: { label: "Owner", detail: "Everything, including naming other owners." },
  admin: { label: "Admin", detail: "Manages people and shared knowledge bases." },
  member: { label: "Member", detail: "Uses the company's workspace." },
};

/** Fixed wording for a failed call about a company's people. Server text is never shown. */
export function workspaceErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "workspace_role_insufficient":
        return "Your role in this company doesn't allow that.";
      case "workspace_last_owner":
        return "A company needs at least one owner. Make someone else an owner first.";
      case "workspace_name_mismatch":
        return "The company's name has changed. Reload the page and try again.";
      case "workspace_already_member":
        return "You are already in this company. Choose it from the workspace list.";
      case "workspace_member_not_found":
        return "That person is no longer in this company.";
      case "workspace_invitation_not_found":
        return "That link no longer works. If you have just joined, reload the page; otherwise ask for a new link.";
      case "workspace_too_many_invitations":
        return "This company has too many open links. Cancel some that nobody will use, or try again tomorrow.";
      case "workspace_not_found":
        return "You no longer have access to this company.";
    }
    if (error.kind === "forbidden") return "Your sign-in does not have permission to do that.";
  }
  return dataErrorText(error);
}
