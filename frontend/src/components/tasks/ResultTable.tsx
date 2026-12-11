// The first rows of a task's expected result. Every value is from the
// customer's database and is shown as text.

import type { TaskPackage } from "@/api/client";
import { cellText, rowsShown } from "@/lib/tasks";

export function ResultTable({ found }: { found: TaskPackage }) {
  return (
    <>
      <p className="muted small">{rowsShown(found.rows.length, found.total_rows)}</p>
      {found.rows.length > 0 ? (
        <div className="scroll">
          <table className="table compact">
            <thead>
              <tr>
                {found.columns.map((column, n) => (
                  <th scope="col" key={n}>
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {found.rows.map((row, r) => (
                <tr key={r}>
                  {row.map((value, c) => {
                    const cell = cellText(value);
                    return (
                      <td key={c} className={cell.none ? "muted" : undefined}>
                        {cell.text}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </>
  );
}
