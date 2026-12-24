import { useState } from "react";

import { displaySafe } from "./displaySafe";
import { Toggle } from "./Toggle";

/** `sql` with each long blank stretch replaced by a marker: one could push the end of the
 * statement, such as a filter, out of sight, so that the rest looked complete. */
function withoutGaps(sql: string): string {
  return sql.replace(/\s{3,}/g, (gap) =>
    gap.length > 80 || gap.split(/\r\n|\r|\n/).length > 3 ? "\n[blank space removed]\n" : gap,
  );
}

/** The statement behind a card's rows, folded away. It can hold text from a question or the
 * model, so it is shown as React text through `displaySafe`. */
export function SqlToggle({ sql }: Readonly<{ sql: string }>) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Toggle
        open={open}
        label="SQL"
        onToggle={() => {
          setOpen(!open);
        }}
      />
      {open && (
        <pre className="overflow-x-auto rounded-sm bg-muted p-2 font-mono whitespace-pre-wrap">
          <code>{displaySafe(withoutGaps(sql))}</code>
        </pre>
      )}
    </>
  );
}
