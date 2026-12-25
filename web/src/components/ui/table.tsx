import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/** A bordered table with column headers, for a list whose rows have the same parts. */
export function Table({ className, ...props }: ComponentProps<"table">) {
  return (
    <div className="overflow-x-auto rounded-lg border">
      <table className={cn("w-full text-left text-sm", className)} {...props} />
    </div>
  );
}

export function TableHead({ className, ...props }: ComponentProps<"th">) {
  return (
    <th
      scope="col"
      className={cn("px-3 py-2 sm:px-4 text-xs font-medium text-muted-foreground", className)}
      {...props}
    />
  );
}

/** The cell that names its row. */
export function TableRowHead({ className, ...props }: ComponentProps<"th">) {
  return <th scope="row" className={cn("px-3 py-2.5 font-normal sm:px-4", className)} {...props} />;
}

export function TableCell({ className, ...props }: ComponentProps<"td">) {
  return <td className={cn("px-3 py-2.5 sm:px-4", className)} {...props} />;
}
