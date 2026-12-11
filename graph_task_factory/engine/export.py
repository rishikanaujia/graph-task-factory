"""What an export says of the database: the tables its tasks read, from the graph (docs/product/R4.md).

A question with no description of the tables cannot be given to a solver, so an
export carries one. It is read from the graph store and holds **no stored
value**: names, types, keys, and the joins the graph trusts.

A column that is off limits (personal data, or excluded by a person) is listed
by name with why and nothing more; where names of such columns are kept from
models, it is left out, as it is from every prompt.
"""

from __future__ import annotations

from typing import Any

from graph_task_factory.engine.graph.store import GraphStore, usable_join


def schema_of(
    store: GraphStore, tables: list[str], hide_personal_names: bool = False, trust_joins_from: float = 0.8
) -> dict[str, Any]:
    """The named tables as an export describes them, in the order given, and the trusted joins among them.

    A table the graph does not hold is listed as not in the graph, with no columns.
    """
    known = {t.name: t for t in store.read_schema().tables}
    facts = {(f.table, f.column): f for f in store.column_facts()}
    described = []
    for name in dict.fromkeys(tables):
        table = known.get(name)
        if table is None:
            described.append({"name": name, "in_graph": False, "columns": []})
            continue
        columns = []
        for column in table.columns:
            fact = facts.get((name, column.name))
            marked = ""
            if fact is not None and fact.off_limits:
                marked = "excluded" if fact.excluded else "personal data"
            if marked and hide_personal_names:
                continue
            entry: dict[str, Any] = {
                "name": column.name,
                "type": column.data_type.value,
                "native_type": column.native_type,
            }
            entry["nullable"] = column.nullable
            if marked:
                # No task reads it out; its name is here so that the table is described whole.
                entry["marked"] = marked
            columns.append(entry)
        described.append(
            {
                "name": name,
                "in_graph": True,
                "is_view": table.is_view,
                "primary_key": list(table.primary_key),
                "columns": columns,
            }
        )
    wanted = set(tables)
    shown = {(t["name"], c["name"]) for t in described for c in t["columns"]}
    joins = []
    for join in store.joins():
        ends = (join["from_table"], join["from_column"]), (join["to_table"], join["to_column"])
        if not usable_join(join, trust_joins_from) or not {ends[0][0], ends[1][0]} <= wanted:
            continue
        if ends[0] not in shown or ends[1] not in shown:
            continue
        joins.append(
            {
                "from_table": ends[0][0],
                "from_column": ends[0][1],
                "to_table": ends[1][0],
                "to_column": ends[1][1],
                # declared by the database, confirmed or added by a person, or inferred by the graph.
                "origin": join["origin"],
                "cardinality": join.get("cardinality"),
            }
        )
    joins.sort(key=lambda j: (j["from_table"], j["from_column"], j["to_table"], j["to_column"]))
    # Which graph this is: the tasks may have been validated on an earlier one, and each record says which.
    return {"snapshot": store.source().get("snapshot"), "tables": described, "joins": joins, "holds_values": False}
