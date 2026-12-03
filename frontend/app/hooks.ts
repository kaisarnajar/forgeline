// Small React hooks used by the chat page.

import { useEffect, useRef } from "react";

// While `open`, close on Escape, and on a click anywhere that `isInside` says is outside.
// Without `isInside`, only Escape closes.
export function useDismiss(open: boolean, onClose: () => void, isInside?: (target: Element) => boolean) {
  const latest = useRef({ onClose, isInside });
  latest.current = { onClose, isInside };

  useEffect(() => {
    if (!open) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") latest.current.onClose();
    }
    function onPointerDown(event: PointerEvent) {
      const { isInside, onClose } = latest.current;
      if (isInside && !isInside(event.target as Element)) onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [open]);
}

// Small, so even a short scroll up stops the auto-scroll.
const AT_BOTTOM_PX = 16;

// Keep a scrolling list at the bottom as content arrives, but only while the user is already
// there, so scrolling up to read isn't interrupted. followAgain() jumps back (e.g. on send).
export function useAutoScroll<T extends HTMLElement>(content: unknown[]) {
  const ref = useRef<T>(null);
  // A ref, not state: it changes on every scroll and nothing needs to re-render.
  const atBottom = useRef(true);

  useEffect(() => {
    const list = ref.current;
    if (list && atBottom.current) list.scrollTop = list.scrollHeight;
  }, content); // eslint-disable-line react-hooks/exhaustive-deps

  function onScroll() {
    const list = ref.current;
    if (list) atBottom.current = list.scrollHeight - list.scrollTop - list.clientHeight < AT_BOTTOM_PX;
  }

  return { ref, onScroll, followAgain: () => (atBottom.current = true) };
}
