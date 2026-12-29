import { displaySafe } from "@/features/chat/displaySafe";
import { PersonalDataSection } from "@/features/datasources/DataSection";

import type { DataDeps } from "./api";
import { EraseSection } from "./EraseSection";
import { ExportSection } from "./ExportSection";
import { MemoriesSection } from "./MemoriesSection";

export function DataScreen({
  deps,
  onErased,
  workspace,
}: Readonly<{
  deps: DataDeps;
  onErased: () => void;
  /** The workspace this page covers, for people who have more than one. */
  workspace?: string | undefined;
}>) {
  return (
    <section
      aria-label="Your data"
      className="mx-auto w-full max-w-3xl animate-in space-y-6 px-4 py-8 duration-300 fade-in-0"
    >
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Your data</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          See what neuron remembers about you, take a copy, or erase it.
        </p>
        {workspace !== undefined && (
          <p className="mt-1 text-sm font-medium">
            This covers only this workspace: {displaySafe(workspace)}.
          </p>
        )}
      </div>
      <MemoriesSection deps={deps} />
      {deps.company === undefined && <PersonalDataSection deps={deps} />}
      <ExportSection deps={deps} />
      <EraseSection deps={deps} onErased={onErased} />
    </section>
  );
}
