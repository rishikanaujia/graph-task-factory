# Design: the engine

**Status: draft, revised 7 December 2026. Not built. Thresholds marked "starting value" are guesses to be replaced by measurements.**

This page covers the engine only. The system around it is in [TDD.md](TDD.md).

## 1. Pipeline

```
database ─► 1 Environment ─► 2 Graph ─► 3 Propose ─► 4 Author ─► 5 Validate ─► 6 Package ─► report
                                            ▲                        │
                                            └─── repair or reject ◄──┘
```

1. **Environment.** Connect, confirm the account can read the scope, record a snapshot of the scope's state.
2. **Graph.** Read the schema, profile columns, index values, infer joins. Kept between runs and rebuilt when the snapshot changes.
3. **Propose.** Draw task outlines from the graph; a model turns each into something a person would ask; invalid and near-duplicate proposals are dropped.
4. **Author.** A model writes the question and the reference SQL.
5. **Validate.** Run the checks below. A failure goes back for a limited number of repairs, then the task is rejected.
6. **Package.** Write each accepted task to a folder with its evidence, and a report for the run.

## 2. Environment: scope and snapshot

A **scope** is the set of tables and views tasks may use. A view is read like a table; its definition is recorded.

A **snapshot** is a fingerprint of the scope when a task was validated: for each table, its columns and types, its row count and, where the cost is acceptable, a checksum of its contents. Its id is a short hash of all of those, such as `s-9864ff6`. A database has no commit to pin, so the fingerprint is what says whether a task's expected result still holds. A task whose snapshot no longer matches is **stale**: it is re-validated, never silently trusted.

A later phase adds **portable snapshots**: the scoped tables written to files, so a task can be run away from the source database.

## 3. The graph

One Relate store per connection.

### Nodes

| Label | Key | Main properties |
|---|---|---|
| `Source` | connection id | database type, database name, when built, snapshot |
| `Table` | schema-qualified name | whether a view, row count, whether the count is exact, whether it is empty, whether in scope |
| `Column` | table + name | data type, position, distinct count, null share, longest value, **role** (below), whether its values are indexed and why not |
| `Value` | normalised text | the text, lower-cased and trimmed |
| `Note` | id | text, author, when |
| `Task` | task id | shape, the proposal's signature. Only accepted tasks; the task itself is stored as a package, not in the graph |

A `Value` node is shared: the text `mathematics` is one node however many columns hold it. The stored spelling and the row count belong to the edge to each column.

### Relationships

| Type | From → to | Properties |
|---|---|---|
| `HAS_TABLE` | `Source` → `Table` | |
| `HAS_COLUMN` | `Table` → `Column` | |
| `HAS_VALUE` | `Column` → `Value` | stored spelling, rows holding it, whether read from a sample |
| `JOINS` | `Column` → `Column` | origin (`declared`, `inferred`, `recorded`), status (`proposed`, `confirmed`, `rejected`), share of each side's values found in the other, whether each side is unique, confidence |
| `DESCRIBES` | `Column` → `Column` | a code column and the column that says what each code means |
| `ABOUT` | `Note` → `Table`, `Column` or `Value` | |
| `USES` | `Task` → `Table`, `Column` or `Value` | which accepted tasks drew on what; this is what coverage is counted from |

### Column roles

Decided by rules from the profile, never by a model:

| Role | Rule (starting values) | Values indexed |
|---|---|---|
| `category` | text, at most 50 distinct values | all |
| `name` | text, more distinct values, average length at most 120 characters. A nearly unique column of words, such as people's names, is a name and not an identifier | the most frequent, up to a cap per column |
| `identifier` | named like a key (ends in id, key, uuid or guid); or a whole number that is nearly unique; or text that is nearly unique and written as codes (one unbroken token with a digit in it) | no; a `DESCRIBES` pair keeps its codes and their meanings itself |
| `free_text` | average length above 120 characters | no |
| `measure` | numeric, not a key, and more than two distinct values. A number with at most two (0 and 1 where the database has no true-or-false type) is a `category`: a flag or a code, never totalled | no |
| `date` | a date type, or text most of whose values read as dates | no |
| `empty` | no non-null value | no |
| `other` | a type with nothing to look up (binary, JSON) | no |
| `unprofiled` | the build's query cap was reached before the column | no |

Numbers stored as text are not categories; the build reports how many columns that rule covers. A column a person excluded is not indexed.

Under the cap on values per connection, columns are indexed smallest first: a category's handful of codes is worth more than the last thousand of a long list of names, and no table loses out for where it falls in the alphabet. A column that does not fit is left out whole and says so.

### Personal data

Unless detection is switched off for the workspace, the build marks a column as personal data in either of two ways, both fixed rules and neither a model:

- **by name:** the column's name contains one of the workspace's words (email, phone, ssn and so on);
- **by values:** most of a sample of a text column's values has the shape of an email address, a phone number, or a card or identity number. The sample is read, tested and discarded; it counts against the build's cap on source queries.

A marked column records why it was marked. Its values are never indexed and never sent to a model; where the workspace chooses, its name is kept from the model too, and then no task joins on it, since the model that writes the SQL could not name it. No outline filters on it, returns it or aggregates it, and reference SQL that does is refused by the scope check. It may still be a join key where the workspace allows, because a join compares values inside the database and reads none out.

A person can include a marked column or mark one that was missed. Including lifts the mark and nothing more: the column then has whatever role its profile gives it. With detection switched off, builds skip the step and marks a person made stay.

Where the workspace says a marked column may not be a join key, a pair with one is not inferred and a declared key on one is kept in the graph as blocked, with the reason; a join a person confirmed is kept all the same.

The sample size and the share that must match are starting values to be set by measurement. Detection by shape will miss personal data that has no fixed shape, such as names and free-text notes; it reduces what is exposed and does not guarantee that none is.

### Inferring joins

1. *Propose.* A pair of joinable columns (identifier, category or name) in different tables is proposed by one of three kinds of evidence:
   - **name:** the two columns have the same name. A name found in more than 30% of the tables proposes nothing (a load date, a "created by"); in a database of fewer than ten tables no name is treated that way.
   - **key name:** one column is named for the other's table and column, as `orders.customer_id` is for `customers.id`.
   - **values:** the names differ, but nearly all (90%) of the values indexed for the smaller column are among the other's, and they share at least five.
2. *Measure.* How many of each side's distinct values the other side holds. Where both columns' values are in the graph, whole, that is read from the graph and costs the source nothing. Otherwise it is one statement to the source, which compares up to 1,000 distinct values of each side there and returns only counts, so it is safe on a column marked as personal data.
3. *Score.* Confidence starts from the better of the two overlaps: a foreign key's values are all among the key's, however little of the key it uses. It is then lowered:
   - to 85% when neither side is unique. Two tables that both repeat a term code are joined on it by people, but it is weaker evidence than a key;
   - to 30% of that when, in addition, either side has ten or fewer distinct values. Two flag columns holding Y and N overlap completely and mean nothing. A six-row lookup table is not caught by this, because its side is unique;
   - by half when fewer than three values are shared;
   - by a tenth when the pair was proposed by values alone.

   A pair scoring below 0.3 is not kept.

Each inferred join records its evidence, where it was measured, the two overlaps, whether each side is unique, and its cardinality (many to one, one to one, many to many). It points from the many side to the unique side. A declared foreign key is a join with origin `declared` and is not inferred again. What a person confirms, rejects or records outranks inference and survives a rebuild.

**Only joins that are declared, confirmed, recorded, or inferred with confidence of at least 0.8 are used to propose tasks,** and never one a person rejected, declared or not. A wrong join makes a task whose SQL runs and means nothing, and no later check sees that. The rule is one function, used wherever joins are chosen.

**What a person decides** is handed to each build and applied by it (slice P4): a rejected join is kept as rejected; a confirmed one is kept however weak; one a person added is measured and recorded as theirs, and kept without figures when it cannot be measured; an excluded column is not read and is used by no task; a column a person marked is personal data, and one they included is not. Where two decisions disagree the cautious one holds.

**Codes and what they mean** (`DESCRIBES`, `graph/describes.py`, docs/product/R17.md): after the joins, the build links a code column to the column of its table that says what each code means, by fixed rules on the profile and never a model. The table is a lookup: at most 1,000 rows (a guess), read whole, the code column unique in it and joined to by a usable join from another table. The description is a text column of role name or category, not off limits, no shorter on average than the codes and with at least nine tenths as many distinct values (a guess; without it a table of returns had its order numbers "described" by the five reasons for a return). Of several, in the order most varied, longer, first by name, the first is taken, unless it repeats its code (the code a word of its own in at least half the meanings, a guess): then the first that does not and is no longer on average, a term's description in place of its selector "2022SP-Spring Term 2021-2022", or, when the first is only the code again, any that does not repeat it. A longer one is not the same words without the code: the sample's product names hold their ids, and the column beside them holds JSON. Of two columns found to describe each other, one pair. The codes and their candidate descriptions are read in one statement per code, counted against the build's cap, and kept on the relationship; a pair whose meanings could not be read whole is not linked, and the build report names it. A pair a person rejected is handed to the build, written as rejected, read from nothing and used by nothing; the code's next description is considered in its place. A table's page in the application shows its pairs with their first twenty codes and meanings, and an editor rejects one there, as they reject a join.

## 4. Proposing tasks

A proposal starts as an **outline** drawn from the graph, with no model involved:

- a connected set of one to a few tables, linked by usable `JOINS` edges;
- zero or more filters, up to three by default, each on a column of its own and of one kind: the column equal to one of its stored values; equal to one of two or three of them (`IN`); not equal to one (`<>`), only beside another filter; or one side of a **flag**, a column whose values in the graph are exactly two, where the question says what the flag means and never its stored value. No filter is drawn that another already decides: an outline filters on at most one of a family of columns the graph links by shared values, and none on a table whose join column it filters (docs/product/R17.md);
- what is returned: columns to list, or what to group by and, for each group, a count of its rows or the sum, average, minimum or maximum of a measure, with a second such figure beside it in some outlines. An outline grouped on a column of its root may keep only the groups of at least as many rows as the median of its groups' counts, and only where that leaves a group out (`HAVING COUNT(*) >= n`). Tried against the database, the counts are those its query finds after its filters; untried, the floor is drawn only with no filter, from the graph's counts (docs/product/R17.md);
- a **shape**: lookup, filter, join, aggregate, ranking, comparison. Filter, join, aggregate and ranking are drawn so far.

An outline has a **root**: the table it is about. Joins are followed only from the many side to the unique side, so the root's rows are never multiplied and a total taken over it is not inflated. Joins with no unique side are not used unless asked for. A measure is a numeric column of the root that is a quantity; a number that only labels something (a code, a level, a year) is not totalled or averaged. Every joined table must be needed by a filter or by what is returned. A column marked as personal data is never filtered on, listed or grouped by.

Drawing is reproducible: the same graph, options and seed give the same outlines.

Outlines are drawn to spread over the schema and over the **facets** that make a task hard:

| Facet | Read from |
|---|---|
| Joins | The number of `JOINS` edges in the outline |
| Value ambiguity | How many columns hold the filtered value |
| Spelling | Whether the stored value is abbreviated, truncated or a code |
| Lookup | Whether a filter's code is read through its `DESCRIBES` pair: on the code, with the question saying its meaning, or on the meaning, through the lookup table and its join (docs/product/R17.md). A filter outline reads it only on the code |
| Filters | How many filters, and how many of them are a list of values or a value left out (docs/product/R17.md) |
| Figures | Whether each group has a second figure, and whether groups are kept by their count (docs/product/R17.md) |
| Shape | Aggregation, ranking, nesting |

Before any model sees it, an outline drawn for a run is **tried** against the database (`stages/trial.py`, docs/product/R17.md): code writes the query the outline stands for and puts it through checks 1, 2, 3 and 6 as they are. One whose query returns nothing, too much, or holds a condition or a value of a list that changes nothing is dropped, with the check's sentence, and another is used; one whose query cannot be run is dropped too. An outline that keeps groups by their count has its floor set here, from the counts after its filters. The trial accepts nothing: a task is still decided only by the nine checks on the author's SQL, and the trial's query is never shown to a model, stored or packaged. `propose` on the command line tries outlines only when given a connection, and says when it did not.

A model (the **designer**) is then given an outline and the notes on its tables, and returns the intent as a person would have it: what someone would want to know that this outline answers. It may refuse an outline as something nobody would ask.

**Duplicates.** A proposal's signature is its tables, joins, filter columns and shape. Two proposals with the same signature are duplicates; the later is dropped. A run's requested mix (shapes, difficulty) is met by drawing outlines to fit it, not by asking the model for variety.

## 5. Authoring and validation

The **author** model is given the intent, the outline, and the columns and listed values of the outline's tables, and, for each column the outline returns, groups by or totals, the columns of its table a reader could take for it, with a few stored values of each (`look_alikes`: sharing a word of its name that is not the table's or a word of storage, or both flags; docs/product/R17.md, section 7), so that the question names what is returned in words that fit it alone. It returns, as structured output: the question, the reference SQL, and which words of the question each filter and join answers.

The question must be what a person would ask: it names things as people do ("the Mathematics department"), not as the schema does.

### The hard checks

A task is accepted only if all of these pass. Each is decided by running code.

| # | Check | Proves |
|---|---|---|
| 1 | `sql_is_one_read_only_query` | The task cannot change anything |
| 2 | `sql_uses_only_the_scope` and the database can plan it | The task is runnable where it was made |
| 3 | `result_is_meaningful`: it runs within the limits, returns rows, has no column empty in every row, and is not larger than the result cap | The task has an answer worth asking for |
| 4 | `result_is_stable`: the same result on repeated runs | The expected result can be compared against |
| 5 | `question_has_no_solution`: the question contains no table name, column name or SQL | The task is not given away |
| 6 | `every_clause_matters`: removing any one filter, join, or value of a list of values changes the result | Nothing in the SQL is decoration, and each condition can be tested for |
| 7 | `joins_are_sound`: every join is one the graph accepts, no aggregate is inflated by a join that repeats rows, and no list repeats a row because of a join | The SQL does not answer a different question by accident |
| 8 | `solvers_agree`: independent solver runs, given only the question and the scope's schema, return the reference result; and no rival result is reached by more than one of them | The question is answerable, and is not read two ways |
| 9 | `sql_follows_the_outline`: the SQL reads exactly the outline's tables and applies each of its filters, of its kind, with its stored values, and the outline's floor on groups' counts | The task is the one that was drawn, so its difficulty and its place in the graph are true of it |

Checks 1 to 7 and 9 are deterministic: the same task gives the same outcome every time. They run in this order, stopping at the first that fails: 1, 5, 2, 9, 7, 3, 4, 6. The cheap ones that need no query come first, and each later check relies on the earlier ones. Check 9 was added in slice E7, when a run showed an author changing an outline's grouping and adding a filter of its own: the SQL was valid, and no longer the task whose facets had been measured.

How three of them are decided in practice:

- *Check 5* refuses SQL in the question and any table or column name with an underscore or a digit in it. A name that is an ordinary word ("customers", "status") is not a giveaway: a person asking about customers says so.
- *Check 6* removes each condition of a WHERE or HAVING in turn and runs the query again, and then each value of a list of two or more literal values (`IN`, `NOT IN`) on its own: a value whose removal changes nothing is decoration too. The outline cannot know whether two filters keep the same rows; this check is where that is found. A join cannot be taken out that way, so a joined table must instead be read by something other than its join, or link two other tables, or be the table the query counts rows of.
- *Check 7* refuses a pair of columns equated across two tables unless the graph trusts that join, and refuses a SUM, AVG or COUNT over a table whose rows a join repeats. MIN, MAX and totals of DISTINCT values are allowed. It also refuses a list (no DISTINCT, GROUP BY or aggregate) that returns only columns of tables a join repeats, when its result, run, holds a row more than once: the solvers' comparison forgives repeated rows, so the expected result would otherwise be the repeated list (docs/product/R13.md). A list outline that returns only columns of joined tables asks for each value once. Check 8 runs models, so its outcome can differ between attempts; what decides it is still the comparison of results, and every solver run is kept in the evidence.

### How check 8 is run

Each of three solver runs (a setting) is given the question and a set of tables, writes its own SQL, and that SQL is checked to be a single read and then run. Two runs (a setting) must return the reference result.

- **What a solver is shown.** The task's own tables among distractors, ten in all: first other tables that hold a value the task filters on, which are the ones a wrong answer would use, then tables joined to the task's own. They are listed by name, so the task's tables are not first. This is weaker than searching the whole scope, which a small model cannot read; the evidence records exactly which tables were shown.
- **How a solver's result is compared.** By the comparison rule, and if that fails, by a looser one that forgives exactly two things: columns in another order or extra columns, and rows repeated. A different value, a missing row or an extra row is a different answer.
- **Three outcomes.** *Agreed*: enough runs matched, and no other result was returned by two or more. *Ambiguous*: two or more runs returned the same other result. *Unsolved*: too few matched and they did not agree on another. Only the first passes.
- **No solver, no pass.** Without a solver configured the check fails; it cannot be skipped.

### What check 8 does and does not prove

It is the only automatic evidence that the question means the SQL. If several solvers that never saw the reference SQL arrive at its result, the question was enough to find the answer. If two of them agree on a *different* result, the question can be read two ways and the task is rejected as ambiguous.

It does not prove correctness. Solvers can share a mistake with the author, especially when all are the same model. For that reason: the solver and the author are different models where the configuration allows, a task records which models took part, and the product never calls a task "correct" on agreement alone. A person's review (below) is the last step.

A task that fails check 8 because no solver reached the reference result is not necessarily wrong: it may be too hard for the solvers used. It is rejected from this run all the same, and reported separately as "unsolved", because it cannot be vouched for.

### Advisory checks

Reported with the task, never decide it:

- **In words.** A model describes the SQL in words; the description is shown beside the question for the reviewer. Built.
- **Not trivial.** Whether a solver shown no tables at all reached the result. Built.
- **Question coverage.** Whether each filter and join was tied by the author to words of the question. Not built.

### Repair

A failure in checks 1 to 7 or 9 goes back to the author with the reason, a limited number of times. A failure in check 8 is not repaired by rewording the question to fit the solvers; the task is rejected.

### Comparing results

One rule, used by validation and by evaluation: column names are ignored; columns are matched in order; rows are compared as a multiset unless the reference SQL's ordering fully determines their order; numbers are compared within a small tolerance; text is compared exactly. A stricter and a looser variant exist for reporting; acceptance uses the one stated in the task.

## 6. Solving and evaluation

A **solver** takes a question and a scope and returns SQL. Three are built; solver agreement uses the second by default:

| Solver | Given |
|---|---|
| Schema only | The scope's tables and columns |
| Schema with values | The same, plus the listed values of category columns |
| Grounded | The same, plus a grounding found in the graph: the stored values the question's words match, the columns that hold them, and the join path between their tables |

The grounded solver is where the graph is used to *answer* rather than to generate. Grounding uses no model, and works in three steps:

1. **Find values.** Runs of the question's words, up to six, are looked up as stored values: first runs of two or more words that are a value exactly; then values of several words that the remaining words account for, where a word accounts for another when one starts the other ("Program" for `Prog`); last, single words that are a value. The full-text index only gathers candidates for the second step; they are ranked by how much of the value the question accounts for, because full-text score alone puts an abbreviated value below a longer one that shares whole words. Two different words of the question, at least, must point at a value found this way.
2. **Rank tables.** A table scores 1 for each of the question's values it holds (0.3 for a single lower-case word, which is often not a reference to data), 1 for each word of the question in its name and 0.25 for each in a column's name. The best ten are suggested, each with its reasons.
3. **Join them.** The trusted joins among the suggested tables, strongest first, and a table that links the best two where nothing joins them directly.

Every match says how it was found, and the question's words that led nowhere are listed. Values of columns marked as personal data are not in the index, so grounding cannot return them. The weights are starting values measured on five questions.

When solvers are scored, none is shown a task's tables. The two schema solvers are shown ten tables chosen by the words their names and columns share with the question; the grounded solver is shown the tables grounding suggests. What each was shown is recorded, with whether the reference's tables were among them. This differs from validation, where the solver is shown the task's tables among distractors (open question 19).

An outside system is evaluated through the API: it is sent the question and returns SQL or a result.

An **evaluation** gives a set of tasks to a solver, runs what it returns read-only, and compares results. A solver never sees the reference SQL or the expected result. Anything that cannot be judged is not solved, with its reason.

## 7. Agents

Four, each a model call with structured output: **designer** (outline to intent), **author** (question and SQL), **solver** (question to SQL), **describer** (SQL to words, for the advisory back-translation). Drawing outlines, detecting duplicates, validation, comparison and packaging are plain code on purpose.

## 8. Connectors

One interface, one implementation per database type: list tables, views and columns, declared keys, row counts, fingerprint a table, profile a column, read distinct values, measure overlap between two columns, explain, run. Nothing outside a connector contains SQL specific to one database. The first two are MySQL and PostgreSQL; both are built, with SQLite for the engine's own tests.

What differs between them stays inside the connector:

| | MySQL | PostgreSQL |
|---|---|---|
| What is read | One database | One schema of a database, `public` unless the connection names another |
| Schema source | `information_schema` | The system catalogs, which also list materialized views and say which columns a foreign key points at |
| Read-only | The session is set read-only | `default_transaction_read_only`, set and committed on every connection, then checked |
| Time limit | `MAX_EXECUTION_TIME` | `statement_timeout` |
| Bare table names in a model's SQL | Resolve in the database | `search_path` is set to the one schema, so they resolve there and nowhere else |
| A table's fingerprint | `CHECKSUM TABLE` | The row count and the sum of a hash of every row; PostgreSQL has none of its own |
| Row estimates | `information_schema.tables` | The planner's estimate; unknown for a table never analysed |
| Spellings that differ in case | Grouped on the value's bytes, because most collations treat them as equal | Text is compared exactly already |

A connector opens only if its guards took (fail closed).

## 9. Open questions

1. **Does agreement mean what it should?** The share of accepted tasks a person then approves is the test. If it is low, check 8 needs more or different solvers, or review must come before acceptance.
2. **How many solver runs, and how many must agree.** No values yet.
3. **Same-model blindness.** Whether one model as author and solver passes tasks a second model would not.
4. **Near-duplicate tables.** The development database has `FAC_*`, `FCLT_*` and `*_HIST` families. A question about "rooms" fits several; solvers will split between them and the task will be rejected as ambiguous unless the question or a note says which. Whether that loses too many tasks is not known.
5. **Checksums on large tables.** What a snapshot can afford to compute on a table of billions of rows.
6. **Caps.** Set from measurement (roadmap, slices E2 and E3): 5,000 values per column and 300,000 per connection, which on the development database is about 340 MB of memory for one open store. That database wanted 348,000, so the cap already bites on a modest warehouse. Whether to raise it, or to index fewer values of long name columns, is open.
7. **Tasks whose result legitimately changes daily** ("orders this month") cannot have a fixed expected result. For now they are not generated: the author is told to avoid the clock, and check 4 rejects what slips through.
8. **Personal names.** A column of people's names has no shape to detect and is often exactly the lookup value a question filters on. Whether name columns are marked by default is undecided.
9. **Numbers stored as text.** On the development database the rule that they are not categories covers 89 columns, 33 with 50 or fewer distinct values, including the academic years. Treating a numeric text column with few distinct values as a category would index them. Not changed without a decision, because a column of quantities stored as text would then be indexed too.
10. **The default words that mark personal data.** `address` marked 19 building-address columns on the development database. Whether it stays in the default list is open.
11. **Many-to-many joins.** On the development database, 283 of the 529 trusted joins have no unique side: two tables that each repeat a code. Tasks drawn through them multiply rows. The soundness check (check 7) catches inflated totals and, since R13, lists whose rows a join repeats; whether outlines should avoid such joins altogether, or use them only for filters, is open.
12. **Key columns named differently.** A column named like a key is never indexed, so evidence by values cannot pair two differently named key columns. Only a person, or a naming rule, finds those today.
13. **The trust level and the score.** Of the 12 joins in the five reference queries, 8 score 0.8 or more, 3 score between 0.59 and 0.75 (subject identifiers repeated on both sides, 69% to 88% contained), and 1 is not supported by the data at all (two person tables joined on full name share 4% of their names). Lowering the level to admit the three would admit many weaker joins; it is not tuned to five questions.
14. **What is worth asking.** Outlines drawn honestly from the graph include many that nobody would ask (one flag counted by another), and the local model, as designer, refuses none. Rules for what is worth grouping by, a stronger designer, or both.
15. **Code meanings.** A model given `F` invents a meaning for it. Until code columns are linked to their descriptions, intents that involve a code cannot be trusted to say what the code means.
16. **Accepted is not correct.** In slice E7's run, a task asking about "full-time students" was accepted with SQL that filters a living-group type of `F`: valid SQL, invented question. Check 8, built in slice E8, rejected it. What check 8 accepts is still evidence and not proof, and no accepted task has yet been read by a person.
17. **Independent solvers.** With one model as every solver, its runs repeat each other, and "ambiguous" can be one opinion counted twice. Different models for different runs, or a higher temperature, would make agreement worth more. Not built.
18. **Yield.** With one small model in every role, 2 of 12 proposals were accepted. The questions are the weak part. Whether a stronger author raises the yield, and by how much, needs the gateway.
19. **What the validating solver is shown.** In validation a solver is shown a task's own tables among up to ten, chosen from the outline. In slice E10 both tasks accepted that way went unsolved by solvers that had to find their tables from the question: one question fits three tables and does not say which. Showing the validating solver what an evaluated solver sees would reject such tasks and would lower a yield that is already 2 in 12; it would also make acceptance depend on how well tables are found. Not changed without a decision.
20. **People's names.** Personal data is marked by words in a column's name and by the shape of its values. A column of people's names has neither: in slice E11 a `full_name` column was indexed and an accepted task lists customers' names. Adding the word `name` would also mark every product and shop name. Words such as `full`, `first`, `last` and `surname` would catch the common cases; the list is the workspace's to set (APP-9). Not changed without a decision.
21. **Which schema a store was built from.** A PostgreSQL store records its database and not its schema, so `run` cannot refuse a store built from another schema of the same database.
