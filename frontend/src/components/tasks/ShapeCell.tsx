// A task's shape and difficulty in a list. A task a person edited beyond its
// outline has neither measured, and the list says so once, not twice.

import { NOT_MEASURED } from "@/lib/edits";
import { shapeLabel } from "@/lib/runs";

export function ShapeCell({ shape, difficulty }: { shape: string; difficulty: string }) {
  if (shape === NOT_MEASURED && difficulty === NOT_MEASURED) {
    return (
      <>
        Not measured
        <span className="muted small cell-sub">edited beyond its outline</span>
      </>
    );
  }
  return (
    <>
      {shape === NOT_MEASURED ? "Not measured" : shapeLabel(shape)}
      <span className="muted small cell-sub">{difficulty}</span>
    </>
  );
}
