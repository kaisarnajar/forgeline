import { useEffect, useRef } from "react";

type Props = {
  open: boolean;
  title: string;
  message: string;
  confirmLabel: string;
  danger?: boolean; // a red confirm button, for deleting
  onConfirm: () => void;
  onCancel: () => void;
};

// Our own confirm dialog, used instead of the browser's window.confirm.
// <dialog> gives us Escape to cancel, focus kept inside, and the dimmed page.
export default function ConfirmDialog({ open, title, message, confirmLabel, danger, onConfirm, onCancel }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    if (open) dialog.current?.showModal();
    else dialog.current?.close();
  }, [open]);

  return (
    <dialog
      ref={dialog}
      className="confirm-dialog"
      onCancel={(event) => {
        event.preventDefault(); // Escape: let the page close it, so `open` stays right
        onCancel();
      }}
      onClick={(event) => event.target === dialog.current && onCancel()} // a click on the dimmed page
    >
      {/* The padding is on this box, so a click on the dialog itself is always outside it. */}
      <div className="confirm-body">
        <h2>{title}</h2>
        <p>{message}</p>
        <div className="confirm-buttons">
          <button type="button" className="ghost" onClick={onCancel}>
            Cancel
          </button>
          <button type="button" className={danger ? "danger" : ""} onClick={onConfirm} autoFocus>
            {confirmLabel}
          </button>
        </div>
      </div>
    </dialog>
  );
}
