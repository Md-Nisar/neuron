import { Button } from "@/components/ui/button";

/** Why something could not be loaded, and a way to ask again. */
export function LoadError({ text, onRetry }: Readonly<{ text: string; onRetry: () => void }>) {
  return (
    <div role="alert" className="space-y-2 text-sm">
      <p className="text-destructive">{text}</p>
      <Button type="button" variant="outline" size="sm" onClick={onRetry}>
        Try again
      </Button>
    </div>
  );
}
