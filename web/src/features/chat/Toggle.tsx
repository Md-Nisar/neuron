import { ChevronRight } from "lucide-react";

export function Toggle({
  open,
  label,
  onToggle,
}: Readonly<{ open: boolean; label: string; onToggle: () => void }>) {
  return (
    <button
      type="button"
      aria-expanded={open}
      className="flex cursor-pointer items-center gap-1 rounded-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
      onClick={onToggle}
    >
      <ChevronRight aria-hidden="true" className={open ? "size-3.5 rotate-90" : "size-3.5"} />
      {label}
    </button>
  );
}
