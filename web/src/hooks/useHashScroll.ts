import { useEffect } from "react";
import { useLocation } from "react-router";

/** How long to keep the target in view while panels above it load and change height. */
export const SETTLE_MS = 3000;
const USER_EVENTS = ["wheel", "touchstart", "keydown", "mousedown"] as const;

/**
 * Scrolls to the element named by the URL's #hash (a notification opens
 * `/admin/dashboard#worth-a-look`). The page draws after its data loads, so the browser's own
 * jump finds nothing: this waits for the element, then keeps it in view while the layout
 * settles, and stops as soon as the user touches, scrolls or presses a key.
 */
export function useHashScroll(): void {
  const { pathname, hash } = useLocation();

  useEffect(() => {
    const id = decodeURIComponent(hash.replace(/^#/, ""));
    if (!id) return;
    const jump = () => document.getElementById(id)?.scrollIntoView({ block: "start" });
    const observer = typeof MutationObserver === "function" ? new MutationObserver(jump) : null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let done = false;
    const stop = () => {
      if (done) return;
      done = true;
      observer?.disconnect();
      clearTimeout(timer);
      for (const e of USER_EVENTS) window.removeEventListener(e, stop);
    };
    for (const e of USER_EVENTS) window.addEventListener(e, stop, { passive: true });
    observer?.observe(document.body, { childList: true, subtree: true, attributes: true });
    timer = setTimeout(stop, SETTLE_MS);
    jump();
    return stop;
  }, [pathname, hash]);
}
