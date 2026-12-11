import type { TaskResultItem } from "./api";

function csvCell(value: unknown): string {
  const text = value === null || value === undefined ? "" : String(value);
  return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

/** One CSV row per result item, with scalar fields of `data` flattened. */
export function resultsToCsv(items: TaskResultItem[]): string {
  const extraKeys: string[] = [];
  for (const item of items) {
    for (const [key, value] of Object.entries(item.data ?? {})) {
      const isScalar = value === null || ["string", "number", "boolean"].includes(typeof value);
      if (isScalar && !extraKeys.includes(key)) extraKeys.push(key);
    }
  }
  const headers = ["device_id", "result_type", "status", ...extraKeys];
  const lines = [headers.join(",")];
  for (const item of items) {
    const row = [item.device_id ?? "", item.result_type, item.status];
    for (const key of extraKeys) row.push(csvCell(item.data?.[key]));
    lines.push(row.map((c) => csvCell(c)).join(","));
  }
  return lines.join("\n");
}

/** Human-readable text summary for copy/paste into a ticket or report. */
export function resultsToText(items: TaskResultItem[]): string {
  return items
    .map((item) => {
      const name = item.device_id ? `Device ${item.device_id.slice(0, 8)}` : "External result";
      const detail = JSON.stringify(item.data ?? {}).slice(0, 500);
      return `${name} · ${item.result_type} · ${item.status}\n${detail}`;
    })
    .join("\n\n");
}

export function downloadText(filename: string, text: string): void {
  const blob = new Blob([text], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}
