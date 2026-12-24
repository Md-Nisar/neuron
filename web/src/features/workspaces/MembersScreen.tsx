import { displaySafe } from "@/features/chat/displaySafe";
import type { DataDeps } from "@/features/data/api";

import type { Workspace } from "./api";
import { LeaveSection } from "./LeaveSection";
import { ROLE_TEXT } from "./messages";

/** A company's page: the caller's role and the way out. */
export function MembersScreen({
  deps,
  workspace,
  onLeft,
}: Readonly<{ deps: DataDeps; workspace: Workspace; onLeft: () => void }>) {
  return (
    <section
      aria-label="Company"
      className="mx-auto w-full max-w-3xl animate-in space-y-6 px-4 py-8 duration-300 fade-in-0"
    >
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{displaySafe(workspace.name)}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Your role: {ROLE_TEXT[workspace.role].label}. Nobody in the company, owners included, can
          read your private chats, memories or unshared knowledge bases.
        </p>
      </div>
      <LeaveSection deps={deps} onLeft={onLeft} />
    </section>
  );
}
