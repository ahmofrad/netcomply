import { statusBadge, statusHelp, statusLabel } from "@/lib/status";

/** Status pill with a plain-language label (never color alone, AGENTS.md §21). */
export default function StatusBadge({ status }: { status: string }) {
  const help = statusHelp(status);
  return (
    <span
      className={statusBadge(status)}
      title={help ? `${statusLabel(status)} — ${help}` : status}
    >
      {statusLabel(status)}
    </span>
  );
}
