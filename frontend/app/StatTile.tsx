type Props = {
  value: string | number;
  label: string;
  warn?: boolean;
};

export default function StatTile({ value, label, warn }: Props) {
  return (
    <div className={`stat-tile ${warn ? "warn" : ""}`}>
      <strong>{value}</strong>
      <span>{label}</span>
    </div>
  );
}
