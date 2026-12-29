import { useEffect, useState } from "react";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { displaySafe } from "@/features/chat/displaySafe";
import type { DataDeps } from "@/features/data/api";
import { listSources, type DataSource } from "@/features/datasources/api";
import { DataSection, MemberDataSection } from "@/features/datasources/DataSection";
import { ApiError } from "@/lib/request";

import type { Workspace } from "./api";
import { CompanyExportSection } from "./CompanyExportSection";
import { DeleteSection } from "./DeleteSection";
import { InvitationsSection } from "./InvitationsSection";
import { LeaveSection } from "./LeaveSection";
import { MembersSection } from "./MembersSection";
import { ROLE_TEXT } from "./messages";
import { UsageSection } from "./UsageSection";

/** A company's page: tabs for its owners and admins, and the way out for everyone. */
export function MembersScreen({
  deps,
  workspace,
  onLeft,
}: Readonly<{ deps: DataDeps; workspace: Workspace; onLeft: () => void }>) {
  const [tab, setTab] = useState("people");
  const [peopleVersion, setPeopleVersion] = useState(0);
  // Databases are off in most services, and then nothing here speaks of them.
  const [hasData, setHasData] = useState(false);
  const [sources, setSources] = useState<DataSource[]>([]);
  useEffect(() => {
    let stale = false;
    listSources(deps).then(
      (found) => {
        if (stale) return;
        setHasData(true);
        setSources(found);
      },
      (error: unknown) => {
        const off = error instanceof ApiError && error.kind === "not_found";
        if (!stale) setHasData(!off);
      },
    );
    return () => {
      stale = true;
    };
  }, [deps]);
  return (
    <section
      aria-label="Company"
      className="mx-auto w-full max-w-3xl animate-in space-y-6 px-4 py-8 duration-300 fade-in-0"
    >
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{displaySafe(workspace.name)}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {/* Owners and admins see their role in the list of people. */}
          {workspace.role === "member" && `Your role: ${ROLE_TEXT.member.label}. `}
          Nobody else here can read your chats, memories or unshared knowledge bases.
        </p>
      </div>
      {workspace.role === "member" ? (
        <>
          <MemberDataSection sources={sources} />
          <LeaveSection deps={deps} onLeft={onLeft} />
        </>
      ) : (
        <Tabs
          activationMode="manual" // a tab loads its data: arrow keys only move past it
          value={tab}
          onValueChange={(next) => {
            setTab(next);
            setPeopleVersion((version) => version + 1);
          }}
        >
          <TabsList aria-label="Company sections">
            <TabsTrigger value="people">People</TabsTrigger>
            <TabsTrigger value="invitations">Invitations</TabsTrigger>
            {hasData && <TabsTrigger value="data">Data</TabsTrigger>}
            <TabsTrigger value="usage">Usage</TabsTrigger>
            <TabsTrigger value="settings">Settings</TabsTrigger>
          </TabsList>
          <TabsContent value="people">
            <MembersSection deps={deps} role={workspace.role} />
          </TabsContent>
          {/* Kept while another tab shows: a new link cannot be shown again. */}
          <TabsContent value="invitations" forceMount hidden={tab !== "invitations"}>
            <InvitationsSection deps={deps} version={peopleVersion} />
          </TabsContent>
          <TabsContent value="data">
            <DataSection deps={deps} />
          </TabsContent>
          <TabsContent value="usage">
            <UsageSection deps={deps} />
          </TabsContent>
          <TabsContent value="settings" className="space-y-6">
            {workspace.role === "owner" && <CompanyExportSection deps={deps} />}
            <LeaveSection deps={deps} onLeft={onLeft} />
            {workspace.role === "owner" && (
              <DeleteSection deps={deps} workspace={workspace} onDeleted={onLeft} />
            )}
          </TabsContent>
        </Tabs>
      )}
    </section>
  );
}
