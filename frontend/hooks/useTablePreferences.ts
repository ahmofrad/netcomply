"use client";

import { useEffect, useState } from "react";

/** Table density persisted in the browser: "normal" or "compact". */
export type TableDensity = "normal" | "compact";

export function useTableDensity() {
  const [density, setDensity] = useState<TableDensity>("normal");

  useEffect(() => {
    try {
      if (localStorage.getItem("nc-table-density") === "compact") setDensity("compact");
    } catch {
      /* private mode */
    }
  }, []);

  function setDensityPreference(next: TableDensity) {
    setDensity(next);
    try {
      localStorage.setItem("nc-table-density", next);
    } catch {
      /* private mode */
    }
  }

  return { density, setDensity: setDensityPreference };
}
