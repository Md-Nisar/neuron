import { useEffect, useRef } from "react";

/** For the heading of a view that replaces another: the control that opened it is gone. */
export function useFocusOnMount() {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, []);
  return heading;
}
