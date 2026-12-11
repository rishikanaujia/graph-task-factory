# Problem statement

**Status: draft, revised 7 December 2026.**

## The problem

Teams want AI models to answer questions from their databases. Before trusting one, they need to know how often it is right **on their own database**, and whether a new model, a new prompt or a schema change made it better or worse.

Public benchmarks cannot tell them. They measure models on other people's schemas, which the models may have seen, and enterprise warehouses are harder than those schemas in ways that are particular to each one: hundreds of tables, no declared keys, the same value stored in dozens of columns, codes that need a lookup table.

A private benchmark answers the question, but writing one by hand means a person who knows the warehouse composing questions and correct SQL one at a time. Having a model write the tasks is cheap, but a model-written task is untrustworthy: the SQL may be wrong, the question may be ambiguous, or the task may be trivial.

## What the product does about it

Graph Task Factory connects to a database, builds a graph of what is in it, and generates tasks from that graph. Each task is a question in plain words, reference SQL, the expected result, and the evidence of every check it passed. A task is accepted only on what queries return when they are run, never on a model's opinion of it.

The tasks are then used to measure models and text-to-SQL systems on that database.

## Why a graph

A graph of tables, columns, stored values and joins is what makes generated tasks varied and hard in the ways real questions are:

- A task is drawn from a **connected piece of the graph**: a join path and some filters on stored values. It cannot ask for a join that does not exist.
- **Difficulty can be stated**, not guessed: how many joins, how many columns hold the filtered value, whether a code must be looked up.
- **Variety can be controlled**: two proposals over the same piece of the graph are duplicates, and coverage of the schema can be reported.

## Evidence that real warehouses are like this

Measured on 7 December 2026 on the development database, BEAVER's `dw` (an anonymised university data warehouse; see [reference/beaver-questions.md](reference/beaver-questions.md)):

| Fact | Measurement |
|---|---|
| Size | 97 tables, 1,530 columns, about 414,000 rows |
| Declared primary keys | 0 |
| Declared foreign keys | 0 |
| Column names that appear in two or more tables | 306 |
| Columns holding the exact value `Mathematics` | 54 |
| Columns holding `Electrical Eng & Computer Sci` | 18 |
| Columns holding the term code `2012SU` | 17 |
| Columns holding `Provost Area` | 11 |

BEAVER's authors report that the best method in their paper, given no hints, reaches about 11% execution accuracy. That figure is theirs and has not been reproduced here.

## The hard part

In a coding task, the tests are an independent, executable statement of what is wanted. A database task has no such thing: the expected result is produced by the reference SQL itself. Running the SQL proves it is valid; it does not prove that it answers the question.

Whether a question means a query is a judgement about language, and no single deterministic check decides it. This product's answer, set out in [DESIGN.md](DESIGN.md), has three parts: independent solvers given only the question must arrive at the same result; every clause of the SQL must change the result; and a person reviews a task before it is used. The limits of that answer are stated wherever a task's correctness is claimed.

## Origin

The project began as an idea for the **Relate by Neo4j Hackathon** ("Context, Connected"), which celebrates the launch of Relate, Neo4j's open-source embedded graph database for AI agents. The hackathon closes on 11 December 2026 at 6:00 PM PST. The idea follows an earlier project by the same owner that generates validated coding tasks from a code repository; this one does the same for a database.

On 7 December 2026 the owner decided that the hackathon date no longer decides scope: the goal is a production-ready product. Whether to submit a version to the hackathon is open (see below). If it is submitted, these rules apply and are recorded here so they are not forgotten:

- The project must have been started on or after 11 November 2026, and reused earlier code must be disclosed. This repository's first commit is after that date. **No code is copied from earlier projects**; ideas from them are rebuilt.
- The repository must be public, tagged with the GitHub topic `relate`, and stay so through 17 December 2026.
- A submission needs setup instructions a judge can follow, a demo (a video of up to two minutes or a working link), and a statement of which Relate capabilities, third-party tools and AI tools were used. Significant AI-assisted development must be described.
- Judges supply their own model keys; the instructions must say which provider and model and where the key goes.
- Judging, out of 100: Relate and connected context 30, functionality and completeness 25, usefulness 20, documentation and reproducibility 15, creativity 10.

## Open questions

1. **Is a version submitted to the hackathon?** Decided on 11 December 2026: yes, engine and platform together, in a public repository.
2. **Licence.** Apache-2.0, decided on 11 December 2026.
3. **Product name.** "Graph Task Factory" is the working name. The repository is still called `auto-relate`.
4. **Can BEAVER's data be redistributed?** Its query dataset is tagged MIT on Hugging Face but is gated, and the conditions of access were not readable without signing in; nothing found permits or forbids redistributing excerpts. Until that is settled, no BEAVER data or reference SQL is committed here: only question identifiers, short descriptions, and the names of a few values measured on the database (department and building names), with the paper cited.
