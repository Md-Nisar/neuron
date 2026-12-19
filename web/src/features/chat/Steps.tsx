import { Check, LoaderCircle } from "lucide-react";
import { useState } from "react";

import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceDescription,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/ui/trace";

import { displaySafe } from "./displaySafe";

/** What each tool is doing, then what it did. Only names reach the client, never arguments. */
const LABELS = new Map<string, readonly [running: string, done: string]>([
  ["search_knowledge", ["Searching your documents", "Searched your documents"]],
  ["get_document_excerpt", ["Reading a document", "Read a document"]],
  ["list_knowledge_bases", ["Listing knowledge bases", "Listed knowledge bases"]],
  ["find_tables", ["Finding tables", "Found tables"]],
  ["query_table", ["Reading a table", "Read a table"]],
  ["data_list_sources", ["Listing data sources", "Listed data sources"]],
  ["data_search_semantics", ["Looking up data terms", "Looked up data terms"]],
  ["data_ask", ["Querying your data", "Queried your data"]],
  ["data_query_metric", ["Querying your data", "Queried your data"]],
  ["remember", ["Saving a memory", "Saved a memory"]],
  ["recall", ["Recalling memories", "Recalled memories"]],
  ["forget", ["Forgetting a memory", "Forgot a memory"]],
  ["calculator", ["Calculating", "Calculated"]],
]);

export function stepLabel(name: string, running: boolean): string {
  const known = LABELS.get(name);
  if (known !== undefined) return known[running ? 0 : 1];
  return `${running ? "Using" : "Used"} ${displaySafe(name)}`;
}

export interface Step {
  name: string;
  count: number;
}

/** Tool calls in order, with repeats of the same tool in a row folded into one step. */
export function stepsOf(toolCalls: readonly string[]): Step[] {
  const steps: Step[] = [];
  for (const name of toolCalls) {
    const last = steps.at(-1);
    if (last?.name === name) last.count += 1;
    else steps.push({ name, count: 1 });
  }
  return steps;
}

/** The finished run in one line: each distinct step once, in order. */
export function stepsSummary(steps: readonly Step[]): string {
  return [...new Set(steps.map((step) => stepLabel(step.name, false)))].join(" · ");
}

/**
 * The run's steps, from the tool names the stream announced. Open while the run works before
 * its answer; folded to one line once the answer arrives, unless the user opened or closed it.
 */
export function Steps({
  toolCalls,
  working,
}: Readonly<{ toolCalls: readonly string[]; working: boolean }>) {
  const [chosen, setChosen] = useState<boolean | null>(null);
  const steps = stepsOf(toolCalls);
  const last = steps.at(-1);
  if (last === undefined) return null;
  const open = chosen ?? working;
  const current = steps.length - 1;
  return (
    <Trace>
      <TraceCollapsible open={open} onOpenChange={setChosen}>
        <TraceCollapsibleTrigger>
          <TraceLine status={working ? "running" : undefined}>
            <TraceTitle>
              {working ? `${stepLabel(last.name, true)}…` : stepsSummary(steps)}
            </TraceTitle>
          </TraceLine>
        </TraceCollapsibleTrigger>
        <TraceCollapsibleContent>
          <ol aria-label="Steps" className="flex flex-col gap-2">
            {steps.map((step, index) => {
              const running = working && index === current;
              return (
                <li key={index}>
                  <TraceLine status={running ? "running" : undefined}>
                    <TraceIcon>
                      {running ? <LoaderCircle className="animate-spin" /> : <Check />}
                    </TraceIcon>
                    <TraceTitle>{stepLabel(step.name, running)}</TraceTitle>
                    {step.count > 1 && <TraceDescription>×{step.count}</TraceDescription>}
                  </TraceLine>
                </li>
              );
            })}
          </ol>
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  );
}
