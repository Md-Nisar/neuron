import { Download } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import type { DataDeps } from "@/features/data/api";
import { downloadText, exportFilename } from "@/features/data/exportData";

import { exportWorkspace } from "./api";
import { workspaceErrorText } from "./messages";

/** For owners: the company's people and shared knowledge as a file, which nothing here keeps. */
export function CompanyExportSection({ deps }: Readonly<{ deps: DataDeps }>) {
  const [status, setStatus] = useState<"idle" | "working" | "done">("idle");
  const [left, setLeft] = useState<number | null>(0);
  const [error, setError] = useState<string | null>(null);

  async function download(): Promise<void> {
    setStatus("working");
    setError(null);
    try {
      const { data, notIncluded } = await exportWorkspace(deps);
      downloadText(JSON.stringify(data, null, 2), exportFilename(deps.company ?? "company"));
      setLeft(notIncluded);
      setStatus("done");
    } catch (failure) {
      setError(workspaceErrorText(failure));
      setStatus("idle");
    }
  }

  return (
    <Card asSection aria-labelledby="company-export-heading" className="gap-4">
      <CardHeader>
        <h2 id="company-export-heading" className="flex items-center gap-2 font-semibold">
          <Download aria-hidden="true" className="size-4 text-muted-foreground" />
          Export this company
        </h2>
        <CardDescription>
          Download the list of people and the shared knowledge bases with their documents (names,
          sizes and status, not the files) as one JSON file. Nobody&apos;s private chats, memories
          or unshared knowledge bases are in it.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Button
          type="button"
          variant="outline"
          disabled={status === "working"}
          onClick={() => void download()}
        >
          {status === "working" ? "Preparing…" : "Download company data"}
        </Button>
        <p role="status" className="mt-2 text-sm text-muted-foreground empty:mt-0">
          {status === "done" && "The file was downloaded."}
          {status === "done" &&
            left === null &&
            " No knowledge base is in it, because knowledge is switched off. Any that exist are still stored."}
          {status === "done" &&
            left !== null &&
            left > 0 &&
            ` Not in it, because they are shared only with roles you don't have: ${String(left)} knowledge ${left === 1 ? "base" : "bases"}.`}
        </p>
        {error !== null && (
          <p role="alert" className="mt-2 text-sm text-destructive">
            {error}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
