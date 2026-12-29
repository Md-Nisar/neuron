import { useEffect, useRef, useState } from "react";

import { workspaceErrorText } from "./messages";

/**
 * A list the server holds, and changes to it. Loads and changes go one after another, and each
 * ends by reading the list again, also after a refusal: what was to change may be gone. A new
 * `version` reads it again too, and so does coming back to the page: someone may have joined.
 */
export function useServerList<T>(
  load: () => Promise<T[]>,
  version = 0,
  errorText: (error: unknown) => string = workspaceErrorText,
) {
  const [items, setItems] = useState<T[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const queue = useRef(Promise.resolve());

  async function run(action?: () => Promise<unknown>): Promise<void> {
    let refused: string | null = null;
    try {
      await action?.();
    } catch (failure) {
      refused = errorText(failure);
    }
    try {
      setItems(await load());
    } catch (failure) {
      refused ??= errorText(failure);
    }
    setError(refused);
  }

  function change(action?: () => Promise<unknown>): Promise<void> {
    queue.current = queue.current.then(() => run(action));
    return queue.current;
  }

  useEffect(() => {
    void change();
    // `load` asks for the same list for as long as the page shows this company.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version]);

  useEffect(() => {
    const again = () => void change();
    window.addEventListener("focus", again);
    return () => {
      window.removeEventListener("focus", again);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return { items, error, change };
}
