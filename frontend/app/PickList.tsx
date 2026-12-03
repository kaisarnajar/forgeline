import { ReactNode, Ref } from "react";

type Props<T> = {
  items: T[];
  highlighted: number;
  onPick: (item: T) => void;
  onHighlight: (index: number) => void;
  label: (item: T) => ReactNode;
  listRef?: Ref<HTMLUListElement>;
};

// The list that pops up above the chat box: slash command suggestions, or the model picker.
export default function PickList<T>({ items, highlighted, onPick, onHighlight, label, listRef }: Props<T>) {
  return (
    <ul className="command-suggestions" ref={listRef}>
      {items.map((item, i) => (
        <li key={i}>
          <button
            type="button"
            className={i === highlighted ? "active" : ""}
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
