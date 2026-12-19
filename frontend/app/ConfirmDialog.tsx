import { useEffect, useRef } from "react";

type Props = {
  open: boolean;
  title: string;
  message: string;
  confirmLabel: string;
  danger?: boolean;
  option?: { label: string; checked: boolean; onChange: (checked: boolean) => void }; // an extra checkbox
  onConfirm: () => void;
  onCancel: () => void;
};

// <dialog> gives us Escape to cancel, focus kept inside, and the dimmed page.
export default function ConfirmDialog({ open, title, message, confirmLabel, danger, option, onConfirm, onCancel }: Props) {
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
        {option && (
          <label className="confirm-option">
            <input type="checkbox" checked={option.checked} onChange={(event) => option.onChange(event.target.checked)} />
            {option.label}
          </label>
        )}
        <div className="confirm-buttons">
          {/* A dangerous action doesn't take focus, so Enter can't confirm it by accident. */}
          <button type="button" className="ghost" onClick={onCancel} autoFocus={danger}>
            Cancel
          </button>
          <button type="button" className={danger ? "danger" : ""} onClick={onConfirm} autoFocus={!danger}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </dialog>
  );
}
