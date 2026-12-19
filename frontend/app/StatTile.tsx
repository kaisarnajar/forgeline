type Props = {
  value: string | number;
  label: string;
  warn?: boolean;
};

export default function StatTile({ value, label, warn }: Props) {
  return (
    <div className={`stat-tile ${warn ? "warn" : ""}`}>
      <strong>
        {warn && <span aria-label="Warning">⚠ </span>}
        {value}
      </strong>
      <span>{label}</span>
    </div>
  );
}
