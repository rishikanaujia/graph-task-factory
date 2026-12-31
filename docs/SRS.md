# Software requirements

**Status: draft, revised 7 December 2026. Not approved.** This revision replaces the earlier draft's numbering, which was never approved. From approval on, identifiers are never reused or renumbered; new ones are added at the end of their area.

Each requirement has an identifier, a priority (**M** must, **S** should, **C** could) and the phase it belongs to (see [PRODUCT_PLAN.md](PRODUCT_PLAN.md), section 8).

## 1. Connectors (CON)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| CON-1 | The engine connects to MySQL and PostgreSQL through one connector interface | M | 0 |
| CON-2 | A connector lists tables, views, columns with types, declared primary and foreign keys, and row counts | M | 0 |
| CON-3 | A connector profiles a column: distinct count, null share, longest and average length, uniqueness | M | 0 |
| CON-4 | A connector reads a column's distinct values with their row counts, up to a limit | M | 0 |
| CON-5 | A connector measures the overlap of two columns' distinct values, in the database, returning only counts | M | 0 |
| CON-6 | On a table above a row limit, profiling and value reading use a sample, and the result says it was sampled | M | 0 |
| CON-7 | Every query a connector sends has a time limit | M | 0 |
| CON-8 | A connector sends only reads | M | 0 |
| CON-9 | Nothing outside a connector contains SQL specific to one database type | M | 0 |
| CON-10 | The engine connects to Snowflake | S | 3 |
| CON-11 | The engine connects to Databricks | S | 3 |
| CON-12 | For a database with schemas inside it, a connection reads one schema, the default unless it names another, and SQL run through it resolves bare table names in that schema only | M | 0 |
| CON-13 | A connector says whether its account could change what it reads, from the database's record of the account's rights and without attempting a write; when that cannot be told it says so | M | 1 |
| CON-14 | A connection to a database server is encrypted or plain as its settings say; one that should be encrypted and is not is refused. Checking the server's certificate comes later | M | 1 |
| CON-15 | A connector gives the reason a database could not be used as one of a fixed set, the same for every database type | M | 1 |

## 2. Environment: scope and snapshot (ENV)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| ENV-1 | A scope names the tables and views tasks may use; nothing outside it is read for a task | M | 0 |
| ENV-2 | A snapshot records, for each table in scope, its columns and types and its row count | M | 0 |
| ENV-3 | A snapshot records a checksum of a table's contents where the cost is within a limit, and says where it did not | S | 0 |
| ENV-4 | A task records the snapshot it was validated on | M | 0 |
| ENV-5 | A task whose reference SQL no longer returns the result it was validated with is marked stale and is not frozen into a version until re-validated; a table it reads that has changed is reported beside it | M | 2 |
| ENV-6 | A scope can be written out as a portable snapshot that tasks can be run against away from the source | S | 3 |

## 3. Graph (GRF)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| GRF-1 | A build writes tables, views, columns and declared keys to the graph | M | 0 |
| GRF-2 | Each column is given a role by fixed rules from its profile | M | 0 |
| GRF-3 | Distinct values of columns whose role allows it are written with their stored spelling and row count | M | 0 |
| GRF-4 | A value's text is one node however many columns hold it | M | 0 |
| GRF-5 | A column that was not indexed records why | M | 0 |
| GRF-6 | Joins are proposed between columns from shared names and measured value overlap, each with its evidence and a confidence | M | 0 |
| GRF-7 | A column name that appears in more than a set share of tables proposes no joins | M | 0 |
| GRF-8 | Joins are also proposed between differently named columns whose indexed values overlap strongly | S | 0 |
| GRF-9 | A code column and the column that describes its codes are linked, by fixed rules: both are in a small table, read whole, whose code column is unique and is joined to by a trusted join, and the description says what each code means, preferring one that does not repeat the code. A pair a person rejects is not linked again by a rebuild, and the code's next description is considered in its place (docs/product/R17.md) | S | 0 |
| GRF-10 | A build has caps on values per column, values in total and source queries, and reports when one was reached | M | 0 |
| GRF-11 | A rebuild replaces the previous graph only when it has finished | M | 0 |
| GRF-12 | A rebuild keeps everything a person recorded | M | 1 |
| GRF-13 | Columns whose names suggest personal data are not indexed unless a person includes them | M | 0 |
| GRF-14 | The graph records which accepted tasks use which tables, columns and values | S | 2 |
| GRF-15 | A build also marks a text column as personal data when most of a sample of its values has the shape of an email address, a phone number, or a card or identity number. The sample is not kept | M | 0 |
| GRF-16 | Whether a column is personal data is decided by fixed rules, never by a model | M | 0 |
| GRF-17 | A column marked as personal data records why: its name, its values, or a person | M | 0 |
| GRF-18 | Detection of personal data can be switched off for a workspace. With it off, builds skip the step; columns already marked stay marked | M | 1 |
| GRF-19 | A person can include a marked column or mark one that was missed, and that decision survives a rebuild | M | 1 |
| GRF-20 | The value sampling of GRF-15 counts against a build's cap on source queries | M | 0 |
| GRF-21 | A build reports the stage it is at and, where a stage has countable steps, how many are done; it can be stopped at any report, and a stopped build leaves the previous graph in use and nothing of its own behind | M | 1 |
| GRF-22 | A build applies what people decided: a rejected join is kept as rejected and never used, declared or not; a confirmed join is kept and used whatever its confidence; a join a person added is measured and recorded as theirs; an excluded column is not read, indexed or used by a task | M | 1 |
| GRF-23 | A join a person vouched for that cannot be measured is kept with no figures; nothing is recorded as measured that was not | M | 1 |
| GRF-24 | Notes a person wrote on a table or a column are written into the graph and given to the designer with an outline of that table | S | 1 |
| GRF-25 | Whether a column marked as personal data may be a join key is a setting; where it may not, such a join is not inferred and a declared one is not used, unless a person confirmed it | M | 1 |

## 4. Generation (GEN)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| GEN-1 | A task outline is drawn from the graph by code: tables, joins, filters on stored values, what is returned, a shape. A filter is a column equal to a value, equal to one of a few values, not equal to a value (beside another filter), or one side of a flag (a column with exactly two values); an outline holds up to a set number of filters. What is returned is columns to list, or per group a count, sum, average, minimum or maximum of up to two measures, with groups kept only where their count reaches a threshold read from the graph, on an outline with no filter, where the graph's counts are the groups' (docs/product/R17.md) | M | 0 |
| GEN-2 | Only joins that are declared, confirmed, recorded, or inferred above a confidence floor are used in an outline | M | 0 |
| GEN-3 | A rejected join is never used | M | 1 |
| GEN-4 | Outlines are drawn to meet a run's requested number, shapes and difficulty, and to spread over the scope | M | 0 |
| GEN-5 | Each outline carries its facets: joins, value ambiguity, spelling, lookup, shape | M | 0 |
| GEN-6 | A model turns an outline into an intent, and may refuse it | M | 0 |
| GEN-7 | Proposals with the same signature (tables, joins, filter columns, shape) are duplicates and the later is dropped | M | 0 |
| GEN-8 | A proposal is not repeated for something an earlier accepted task in the workspace already covers | S | 2 |
| GEN-9 | A model writes the question and the reference SQL as structured output validated against a schema | M | 0 |
| GEN-10 | Model answers that do not fit the schema are refused, not repaired by guessing | M | 0 |
| GEN-11 | No outline filters on, returns or aggregates a column marked as personal data. It may join on one where the workspace allows it | M | 0 |
| GEN-12 | The values of a marked column are never sent to a model. Where the workspace chooses, neither is its name, and no task then joins on it | M | 0 |
| GEN-13 | An outline has a root table; joins are followed only from the many side to the unique side, so the root's rows are never multiplied. Joins with no unique side are used only when asked for | M | 0 |
| GEN-14 | The same graph, options and seed draw the same outlines; where outlines are tried against the database (GEN-18), with the same data | M | 0 |
| GEN-15 | A run is made in two steps, proposing and working one proposal into a decided task, so that it can be stored as it goes; a stored proposal read back is worked to the same task | M | 1 |
| GEN-16 | A task can be stopped between two attempts; a stopped task has no outcome and nothing of it is kept | M | 1 |
| GEN-17 | A task the author gave no usable answer for is reported as not written, apart from tasks the checks rejected | M | 1 |
| GEN-18 | Before a model is asked about an outline, code runs the query the outline stands for through checks 1, 2, 3 and 6 against the database, and drops the outline, with the check's sentence, if it fails or cannot be run. A floor on groups' counts is set from the counts that query finds. That query is never shown to a model, stored or packaged, and decides no task (docs/product/R17.md) | M | 1 |

## 5. Validation (VAL)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| VAL-1 | The reference SQL is exactly one read-only statement | M | 0 |
| VAL-2 | The reference SQL uses only tables and columns in the scope, and the database can plan it | M | 0 |
| VAL-3 | It runs within the row and time limits, returns rows, has no column empty in every row, and its result is within the size cap | M | 0 |
| VAL-4 | It returns the same result on repeated runs | M | 0 |
| VAL-5 | The question contains no table name, column name or SQL | M | 0 |
| VAL-6 | Removing any one filter, join, or value of a list of values from the reference SQL changes the result | M | 0 |
| VAL-7 | Every join is one the graph accepts, no aggregate is inflated by a join that repeats rows, and no list repeats a row because of a join | M | 0 |
| VAL-8 | Independent solver runs, given only the question and the scope's schema, return the reference result, and no rival result is reached by more than one of them | M | 0 |
| VAL-9 | A task is accepted only if VAL-1 to VAL-8 and VAL-19 all pass | M | 0 |
| VAL-10 | No setting or flag turns off VAL-1 to VAL-8 or VAL-19 | M | 0 |
| VAL-11 | A check that cannot be carried out counts as failed | M | 0 |
| VAL-12 | A failure in VAL-1 to VAL-7 goes back to the author with the reason, a limited number of times; a failure in VAL-8 is not repaired | M | 0 |
| VAL-13 | A task no solver solved is rejected and reported as unsolved, apart from tasks found ambiguous | M | 0 |
| VAL-14 | Every solver run used in VAL-8 is kept in the evidence, with the model's name | M | 0 |
| VAL-15 | Advisory checks (back-translation, question coverage, triviality) are reported and never decide a task | S | 0 |
| VAL-16 | Results are compared by one rule, the same in validation and evaluation | M | 0 |
| VAL-17 | The product never describes a task as correct on the strength of the checks alone | M | 0 |
| VAL-18 | Reference SQL that filters on, returns or aggregates a column marked as personal data fails the scope check (VAL-2) | M | 0 |
| VAL-19 | The reference SQL reads exactly the tables of the outline the task was drawn from and applies each of the outline's conditions, of its kind, with its stored values. A task with no outline passes | M | 0 |
| VAL-20 | A solver is shown the task's tables among distractors (other tables holding a filtered value, then joined tables), listed by name; which tables and which kind of solver are recorded in the evidence | M | 0 |
| VAL-21 | A solver's result that fails the comparison rule still matches if it holds the reference's columns in another order or among extra columns, or repeats rows; nothing else is forgiven. The evidence says which rule matched | M | 0 |
| VAL-22 | A task failing solver agreement is recorded as ambiguous (two or more runs agreed on another result) or unsolved, apart from tasks the other checks rejected | M | 0 |

## 6. Packages, reports and exports (PKG)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| PKG-1 | Each accepted task is written as a folder holding its question, reference SQL, expected result, scope, snapshot, facets and evidence | M | 0 |
| PKG-2 | The expected result in a package is what the stored SQL returned, not what a model stated | M | 0 |
| PKG-3 | A run writes a report: requested, proposed, attempted, accepted, rejected with reasons, spread over the scope and the facets, model requests and time | M | 0 |
| PKG-4 | A package can be re-validated by itself against the database | M | 0 |
| PKG-5 | Packages are exported as records in the shape common text-to-SQL benchmarks use | S | 2 |
| PKG-6 | An export can leave out the reference SQL and expected result, and says so | S | 2 |
| PKG-7 | A package is read only through one module, which refuses one that is missing a file, cannot be parsed, is of another format, whose expected result does not match its hash, or whose evidence does not show every check passed | M | 0 |
| PKG-8 | Re-validating a package compares each table it reads with its recorded state and reports what changed, whether or not its result still comes back. On the command line a package whose tables changed is reported as stale; in the application a task is stale only when its result no longer comes back (ENV-5) | M | 0 |

## 7. Solvers and evaluation (SOL)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| SOL-1 | A solver is given a question and a scope, and returns SQL. It is never given the reference SQL or the expected result | M | 0 |
| SOL-2 | Built-in solvers: schema only; schema with listed values; grounded | M | 0 |
| SOL-3 | Grounding uses no model: it returns the stored values a question's words match, the columns that hold them and how each was found, and a join path between their tables | M | 0 |
| SOL-4 | A solver's SQL passes the read-only check and runs with the same limits as reference SQL | M | 0 |
| SOL-5 | Whether a solver solved a task is decided by comparing results, and by nothing else | M | 0 |
| SOL-6 | Anything that cannot be judged is not solved, with its reason | M | 0 |
| SOL-7 | An outside system can be evaluated through the API | S | 3 |
| SOL-8 | When solvers are scored, none is shown a task's tables or anything else derived from its reference SQL: each finds its tables from the question | M | 0 |

## 8. Command line (CLI)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| CLI-1 | `graph` builds the graph for a database and scope and reports what is in it, with no model | M | 0 |
| CLI-2 | `run` generates and validates tasks and writes packages and a report | M | 0 |
| CLI-3 | `validate` re-runs the checks on a package | M | 0 |
| CLI-4 | `evaluate` scores the built-in solvers on a folder of packages, and records for each attempt the SQL, the outcome, the tables shown and whether the reference's tables were among them | M | 0 |
| CLI-5 | `models` checks that each configured model role answers | M | 0 |
| CLI-6 | `export` writes packages as benchmark-style records | S | 2 |
| CLI-7 | A database password is read from the environment or a prompt, never from an argument | M | 0 |
| CLI-8 | `schema` shows a database's tables, views, columns, declared keys and row counts, with no model, and marks a row count that is the database's estimate | M | 0 |
| CLI-9 | `find` shows every column of a graph store that holds a value, with the spelling stored in each and the rows that hold it | S | 0 |
| CLI-10 | `joins` lists a graph store's joins with their evidence, for all tables or one, at or above a confidence | S | 0 |
| CLI-11 | `propose` draws task outlines from a graph store and, unless told not to, has the designer word each; it reports outlines refused and attempts that ended early | S | 0 |
| CLI-12 | `run` refuses a graph store that was built from another database than the one it is given | M | 0 |
| CLI-13 | `ground` shows the stored values, tables and joins a question refers to in a graph store, with no model | S | 0 |
| CLI-14 | `test` checks a connection and reports whether the database answered, the tables and views the account can read, whether the connection is encrypted and whether the account could write; it exits with an error when the connection cannot be used | M | 1 |

## 9. Access and workspaces (ACC)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| ACC-1 | A person signs in with an email address and a password | M | 1 |
| ACC-2 | Everything belongs to a workspace; a person sees only workspaces they are a member of | M | 1 |
| ACC-3 | Roles are owner, editor and viewer | M | 1 |
| ACC-4 | An owner invites people by a link | M | 1 |
| ACC-5 | Failed sign-ins are counted and further attempts refused; if they cannot be counted, sign-in is refused | M | 1 |
| ACC-6 | A member creates API tokens for use from a script | S | 3 |
| ACC-7 | A person can sign up with an email address they prove is theirs, when the installation allows it, and is given a workspace of their own whose spending has a ceiling | S | 1 |
| ACC-8 | A person who forgot their password can choose a new one by a link sent to their address; their sessions end | S | 1 |
| ACC-9 | An installation can offer a demo account, signed in to with one press and no password shown, only while its spending has a ceiling | S | 1 |

## 10. Connections, scopes and the graph in the application (APP)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| APP-1 | An editor adds a connection: type, host, port, database, account, password | M | 1 |
| APP-2 | A connection can be tested, and the test says whether the account can write | M | 1 |
| APP-3 | A saved password is never shown again or returned by the API; changing the address requires it again | M | 1 |
| APP-4 | Deleting a connection removes its graph, its tasks' packages and its evaluation results | M | 1 |
| APP-5 | An editor chooses a connection's scope from its tables and views | M | 1 |
| APP-6 | An editor starts a graph build, watches its progress and can cancel it | M | 1 |
| APP-7 | A member browses tables, columns with roles and profiles, values, and joins with their evidence, and searches values | M | 1 |
| APP-8 | An editor confirms, rejects or adds a join; excludes or includes a column; attaches notes | M | 1 |
| APP-9 | An owner sets, for the workspace: whether personal data is detected; the words in a column name that mark it; whether values are also examined; whether marked columns' names are kept from the model; whether a marked column may be a join key | M | 1 |
| APP-10 | The personal-data settings show, per connection, how many columns are marked by name, by values and by a person | S | 1 |
| APP-11 | A member sees a picture of a connection's graph: its tables and the joins between them, each join drawn by whether it is used for tasks, with decisions not yet built shown as such | S | 2 |
| APP-12 | A workspace's home page shows, in figures, its connections and graphs, its tasks by review, its runs and evaluations, and the next step to take; a figure that could not be read is shown as unknown | S | 2 |
| APP-13 | An installation for trying the product is made ready by one command, which writes its settings with fresh secrets and never prints them, and never replaces settings that exist | S | 1 |
| APP-14 | An installation for trying the product can start, beside it, a made-up database to connect to, with an account that can only read | S | 1 |

## 11. Runs, tasks and review (RUN)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| RUN-1 | An editor starts a run on a connection's graph: number of tasks, shapes, most joins, repairs. Difficulty is not chosen: it is read from each task once drawn, and reported. The models are the installation's until a workspace can choose its own (MOD-10) | M | 1 |
| RUN-2 | Before a run starts, the product states what will be sent to the model | M | 1 |
| RUN-3 | A run's page shows each stage, each proposal, each task with its result and each rejection with its reason | M | 1 |
| RUN-4 | A run that is interrupted carries on from what it had stored | M | 1 |
| RUN-5 | A task's page shows its question, reference SQL, expected result, facets, the part of the graph it uses, and every check | M | 1 |
| RUN-6 | Accepted tasks wait for review; a person approves or rejects a named revision | M | 1 |
| RUN-7 | Screens say "Rejected by the checks" or "Rejected in review", never a bare "Rejected" | M | 1 |
| RUN-8 | A task can be edited; the edit becomes a new revision only if it passes the same checks | S | 2 |
| RUN-9 | Earlier revisions can be compared and restored | S | 2 |

## 12. Task sets and evaluations (SET)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| SET-1 | Approved tasks are gathered into a task set | M | 2 |
| SET-2 | A task set is frozen as a version that never changes; freezing is refused while any task in it is not approved | M | 2 |
| SET-3 | An evaluation gives a frozen version to one or more solvers and shows which tasks each solved | M | 2 |
| SET-4 | Two completed evaluations of the same version can be compared; no other pair | M | 2 |
| SET-5 | A frozen version and an evaluation's results can be downloaded | M | 2 |
| SET-6 | A run, an evaluation or a re-check can be scheduled, or started when the scope's snapshot changes | S | 3 |

## 13. Security and operation (SEC)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| SEC-1 | The product never writes to a connected database | M | 0 |
| SEC-2 | Passwords and keys are stored encrypted and decrypted only by a worker; without an encryption key, saving is refused | M | 1 |
| SEC-3 | A database address or model endpoint from a user is validated when saved and again when used | M | 1 |
| SEC-4 | No secret is logged or returned | M | 0 |
| SEC-5 | Result rows are stored only in task packages and evaluation results, never in logs | M | 0 |
| SEC-6 | Every change in a workspace is written to an audit log that cannot be changed | M | 1 |
| SEC-7 | Model-written text is shown as text and never interpreted | M | 1 |
| SEC-8 | With a production setting, the product does not start on an unsafe configuration | M | 2 |
| SEC-9 | The product is installed with Docker Compose from a documented procedure, with backup and restore | M | 2 |
| SEC-10 | What model work cost is recorded per workspace, and a monthly limit can refuse new work | S | 2 |
| SEC-11 | An MCP server offers the graph and task sets to agents | C | 3 |

## 14. Quality (QUA)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| QUA-1 | The engine installs and its tests run without the platform's dependencies, a model, a network or an external database | M | 0 |
| QUA-2 | Every hard check has a test in which a valid task passes it and one in which a task broken in exactly that way fails it | M | 0 |
| QUA-3 | Every figure in a report or a screen is measured or shown as unknown | M | 0 |
| QUA-4 | Nothing specific to one database or one schema is hard-coded | M | 0 |

## 15. Models (MOD)

| ID | Requirement | Pri | Phase |
|---|---|---|---|
| MOD-1 | Models are reached through a LiteLLM proxy and through a local Ollama model, behind one interface | M | 0 |
| MOD-2 | Each agent role (designer, author, solver, describer) is given a provider and a model by settings; an unset role uses the default provider and its default model | M | 0 |
| MOD-3 | If the model a role names cannot be used, the work fails with that reason. It is never done by another model or provider instead | M | 0 |
| MOD-4 | A model's answer is requested as structured output and validated against a schema; an answer that does not fit is refused | M | 0 |
| MOD-5 | The Ollama client sets the context window and an output limit on every request, and turns a model's "thinking" off; each is a setting | M | 0 |
| MOD-6 | Every model request has a connect timeout and a total timeout | M | 0 |
| MOD-7 | No model name, gateway address or key is hard-coded or written to a tracked file | M | 0 |
| MOD-8 | A task's evidence and an evaluation's results name the provider and model of every model call that decided them | M | 0 |
| MOD-9 | The engine runs with every role on the local model, with no key and no network beyond the machine | S | 0 |
| MOD-10 | A workspace chooses each role's provider and model in Settings, and a run or an evaluation may override them | M | 1 |
| MOD-11 | Before work starts, the product says, per role, whether its prompts go to the proxy or stay on the local model | M | 1 |

## 16. Later: tasks that change a database (CHG)

Not specified yet. Phase 4. A task of this kind needs a disposable copy of the database to apply the change to, and tests that fail before the change and pass after it, which is the coding task factory's model applied to a schema.

## 17. Open issues

1. VAL-8 has no numbers yet: how many solver runs, and how many must agree.
2. Whether VAL-8 requires the solver to be a different model from the author, or only prefers it.
3. No performance figures are set.
4. Whether a viewer may start work that reaches a model, which costs money.
5. GRF-15 has no numbers yet: the sample size, and what share of it must match.
