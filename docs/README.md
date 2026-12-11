# Docs

**Status: every page here is a draft, revised on 7 December 2026 and not yet approved.** The engine (roadmap phase 0) is built; the platform is not. Each page says what is proposed, what was measured, and what is still open.

The product is **Graph Task Factory**: point it at a database and it produces validated question-and-SQL tasks for measuring how well AI models query that database. An earlier draft of these pages, written the same day, described a question-answering product; that is now one part of this one (the built-in solvers).

| Page | What it covers |
|---|---|
| [PROBLEM_STATEMENT.md](PROBLEM_STATEMENT.md) | The problem, the evidence for it, and where the project came from (the Relate by Neo4j hackathon) |
| [PRODUCT_PLAN.md](PRODUCT_PLAN.md) | The product as a whole: users, what a task is, user flows, scope, phases, decisions proposed and items still open |
| [SRS.md](SRS.md) | Software requirements: numbered requirements by area, each with a priority and a phase |
| [DESIGN.md](DESIGN.md) | The engine only: the graph, the pipeline stages, the checks, how variation and difficulty are controlled |
| [TDD.md](TDD.md) | Technical design: architecture, code structure, storage, API, background jobs, security, deployment, testing |
| [ROADMAP.md](ROADMAP.md) | Build order, slice by slice, with a status column |
| [RUNNING.md](RUNNING.md) | Starting the web application on one machine, with Docker Compose or without, and making the first account |
| [platform/P1.md](platform/P1.md) | The design of platform slice P1: sign-in, workspaces, roles and the application frame. Agreed and built |
| [platform/P2.md](platform/P2.md) | The design of platform slice P2: connections, their encrypted passwords, the connection test and the first background job. Agreed and built |
| [platform/P3.md](platform/P3.md) | The design of platform slice P3: a connection's scope, graph builds with progress and cancelling, and where graphs are kept. Built |
| [platform/P4.md](platform/P4.md) | The design of platform slice P4: reading a connection's graph through a reader service, a person's decisions about joins and columns, notes, and the workspace's personal-data settings. Agreed and built |
| [platform/P5.md](platform/P5.md) | The design of platform slice P5: runs, from starting one to carrying on after an interruption, with the engine's run taken in steps and a runner service. Agreed and built |
| [platform/P6.md](platform/P6.md) | The design of platform slice P6: a task's page, review, the tasks list and download, with packages read through the reader. Agreed and built |
| [platform/P7.md](platform/P7.md) | The design of platform slice P7: members and invitations by link, reading the audit log, a workspace's choice of models, and what a run starts with. Agreed and built |
| [product/R1.md](product/R1.md) | The design of slice R1, the first of phase 2: task sets, and frozen versions that point at task revisions and never change. Agreed, not built |
| [reference/task-package.md](reference/task-package.md) | What one generated task looks like on disk |
| [reference/beaver-questions.md](reference/beaver-questions.md) | The development database and five hand-written questions used as a yardstick |
| [reference/relate-notes.md](reference/relate-notes.md) | What the Relate 1.5 documentation says that the design depends on, and what has not been checked |

The web application was built to a design template of 39 screens, which is not published. It follows the look of an earlier design by the owner: 19 screens are that design's, reworded for databases, and 20 are new. It shows some things the requirements do not cover yet (single sign-on, notifications, schedules); where the two differ, the requirements decide what is built.

Rules for these pages:

- New scope (a feature, a screen, a connector, a check) is added here first, then built.
- When something is built, the page that describes it is updated in the same change and the item's status in the roadmap changes.
- A figure is either measured, with where and when, or shown as unknown. None is invented.
- Requirement identifiers are never reused or renumbered once the requirements are approved.
- If two pages disagree, that is a defect: say so and resolve it, do not pick one silently.
