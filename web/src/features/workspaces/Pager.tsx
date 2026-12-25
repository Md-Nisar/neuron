import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";

export const PAGE_ROWS = 10;

/**
 * The rows of one page, and the controls below them. The server sends whole lists (ADR 0023), so
 * this only decides how many show. There are no controls while everything fits on one page.
 */
export function usePages<T>(rows: readonly T[], label: string) {
  const [wanted, setPage] = useState(0);
  const last = Math.max(0, Math.ceil(rows.length / PAGE_ROWS) - 1);
  const page = Math.min(wanted, last); // rows may have gone since
  const start = page * PAGE_ROWS;
  const step = (text: string, next: number) => {
    const off = next < 0 || next > last;
    return (
      // Not `disabled`, which would drop the focus of whoever reaches the last page by keyboard.
      <Button
        type="button"
        variant="outline"
        size="sm"
        aria-disabled={off}
        className="aria-disabled:cursor-default aria-disabled:opacity-50"
        onClick={() => {
          if (!off) setPage(next);
        }}
      >
        {text}
      </Button>
    );
  };
  const pager: ReactNode = last > 0 && (
    <nav aria-label={label} className="mt-3 flex items-center gap-2 text-xs text-muted-foreground">
      <span role="status" className="flex-1">
        {`${String(start + 1)}–${String(Math.min(rows.length, start + PAGE_ROWS))} of ${String(rows.length)}`}
      </span>
      {step("Previous", page - 1)}
      {step("Next", page + 1)}
    </nav>
  );
  return { shown: rows.slice(start, start + PAGE_ROWS), pager, setPage };
}
