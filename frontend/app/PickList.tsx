import { ReactNode, Ref, useEffect, useRef } from "react";

type Props<T> = {
  items: T[];
  highlighted: number;
  onPick: (item: T) => void;
  onHighlight: (index: number) => void;
  label: (item: T) => ReactNode;
  listRef?: Ref<HTMLUListElement>;
};

export default function PickList<T>({ items, highlighted, onPick, onHighlight, label, listRef }: Props<T>) {
  const active = useRef<HTMLButtonElement>(null);

  // The list scrolls, so the item picked with the arrow keys stays in view.
  useEffect(() => {
    active.current?.scrollIntoView({ block: "nearest" });
  }, [highlighted]);

  return (
    <ul className="command-suggestions" ref={listRef} role="listbox">
      {items.map((item, i) => (
        <li key={i} role="none">
          <button
            type="button"
            role="option"
            aria-selected={i === highlighted}
            className={i === highlighted ? "active" : ""}
            ref={i === highlighted ? active : null}
            onClick={() => onPick(item)}
            onMouseEnter={() => onHighlight(i)}
          >
            {label(item)}
          </button>
        </li>
      ))}
    </ul>
  );
}
