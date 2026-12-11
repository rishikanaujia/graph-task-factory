"use client";

// Choosing a column of the graph: a table, then one of its columns. The
// columns are asked for when a table is chosen.

import { useEffect, useId, useState } from "react";
import { api } from "@/api/client";

export type Picked = { table: string; column: string };

export function ColumnPicker({
  label,
  workspaceId,
  connectionId,
  tables,
  value,
  onChange,
}: {
  label: string;
  workspaceId: string;
  connectionId: string;
  tables: string[];
  value: Picked;
  onChange: (picked: Picked) => void;
}) {
  const [columns, setColumns] = useState<string[]>([]);
  const tableId = useId();
  const columnId = useId();

  useEffect(() => {
    if (!value.table) return;
    let current = true;
    api.graphTable(workspaceId, connectionId, value.table).then(
      (found) => current && setColumns(found.table.columns.map((c) => c.name)),
      () => current && setColumns([]),
    );
    return () => {
      current = false;
    };
  }, [workspaceId, connectionId, value.table]);

  return (
    <fieldset className="picker">
      <legend>{label}</legend>
      <label className="field" htmlFor={tableId}>
        <span className="field-label">Table</span>
        <select
          id={tableId}
          value={value.table}
          onChange={(event) => {
            setColumns([]);
            onChange({ table: event.target.value, column: "" });
          }}
        >
          <option value="">Choose a table</option>
          {tables.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <label className="field" htmlFor={columnId}>
        <span className="field-label">Column</span>
        <select
          id={columnId}
          value={value.column}
          disabled={!value.table}
          onChange={(event) => onChange({ table: value.table, column: event.target.value })}
        >
          <option value="">Choose a column</option>
          {columns.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </label>
    </fieldset>
  );
}
