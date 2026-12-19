import { ReactNode, useEffect, useId, useRef } from "react";
import Icon from "./Icon";

type Props = {
  open: boolean;
  title: ReactNode;
  wide?: boolean;
  onClose: () => void;
  children: ReactNode;
};

// A modal <dialog> gives the dialog role, Escape, focus kept inside and the page made inert behind it.
export default function Panel({ open, title, wide, onClose, children }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const titleId = useId();

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) {
      opener.current = document.activeElement as HTMLElement | null;
      element.showModal();
    } else if (!open && element.open) {
      element.close();
      opener.current?.focus();
    }
  }, [open]);

  return (
    <dialog
      ref={dialog}
      className={`panel${wide ? " wide" : ""}`}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault(); // Escape: let the page close it, so `open` stays right
        onClose();
      }}
      onClick={(event) => event.target === dialog.current && onClose()} // a click on the dimmed page
    >
      <div className="panel-header">
        <h2 id={titleId}>{title}</h2>
        <button type="button" className="ghost panel-close" onClick={onClose} aria-label="Close">
          <Icon name="close" size={16} />
        </button>
      </div>
      {children}
    </dialog>
  );
}
