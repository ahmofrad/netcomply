"use client";

import { type TableDensity } from "@/hooks/useTablePreferences";

/** Normal / compact spacing switch for data tables. */
export default function DensityToggle({
  density,
  onChange,
}: {
  density: TableDensity;
  onChange: (next: TableDensity) => void;
}) {
  return (
    <label className="field density-toggle">
      Row spacing
      <select
        className="select"
        aria-label="Table row spacing"
        value={density}
        onChange={(e) => onChange(e.target.value as TableDensity)}
      >
        <option value="normal">Normal</option>
        <option value="compact">Compact</option>
      </select>
    </label>
  );
}
