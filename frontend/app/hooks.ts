import { useEffect, useRef, useState } from "react";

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

// For scrolls started from code, which the reduced-motion CSS rule doesn't reach.
export function scrollBehavior(): ScrollBehavior {
  return matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
}

// Small, so even a short scroll up stops the auto-scroll.
const AT_BOTTOM_PX = 16;

// Follows new content only while the user is already at the bottom.
export function useAutoScroll<T extends HTMLElement>(content: unknown[]) {
  const ref = useRef<T>(null);
  // A ref, not state: it changes on every scroll and nothing needs to re-render.
  const atBottom = useRef(true);
  const [scrolledUp, setScrolledUp] = useState(false); // state only for the "Latest" button; set when it flips

  useEffect(() => {
    const list = ref.current;
    if (list && atBottom.current) list.scrollTop = list.scrollHeight;
  }, content); // eslint-disable-line react-hooks/exhaustive-deps

  function onScroll() {
    const list = ref.current;
    if (!list) return;
    atBottom.current = list.scrollHeight - list.scrollTop - list.clientHeight < AT_BOTTOM_PX;
    setScrolledUp(!atBottom.current);
  }

  function followAgain() {
    atBottom.current = true;
    setScrolledUp(false);
  }

  function jumpToLatest() {
    followAgain();
    ref.current?.scrollTo({ top: ref.current.scrollHeight, behavior: scrollBehavior() });
  }

  return { ref, onScroll, followAgain, scrolledUp, jumpToLatest };
}
