# Security review

**Status: done on 10 December 2026, with slice R8 ([product/R8.md](product/R8.md)). All twelve areas were reviewed, each with a second, independent read. Ten high findings were found, and all ten are fixed. Every medium finding is fixed or, where a fix needs more than this review, recorded as a known limit with its reason. The review is by the author and is not independent: see "What this is" below.**

## What this is

This is a review by the author of the code, with a second read of each area by a reviewer given the code, the rule and the attacker and none of the author's reasoning. It is not a penetration test and it is not independent. "Holds" means it held against what was tried, which each entry says. Before the product holds data that matters to someone, have a person who did not build it try to break it; this page is written so that they can start from it.

Every attempt was made against the product running on one machine, with made-up data.

## Who is assumed to be attacking

An outsider with only the application's address; a member of another workspace; a viewer or an editor wanting more; a hostile connected database; a hostile or mistaken model; someone on the installation's network; someone holding a backup or the platform database. Not whoever runs the installation.

## Findings

Severity: **high**, an attacker gets what they want; **medium**, a rule does not hold and using it needs more than the attacker is assumed to have, or gains less; **low**, a defence weaker than it could be, with no use shown.

| # | Severity | What | What became of it |
|---|---|---|---|
| 1 | High | Anyone who knew a person's email address could keep them from signing in: five wrong passwords, repeated every 15 minutes | Fixed |
| 2 | Medium | Requests sent together all passed the limits on attempts | Fixed |
| 3 | Medium | An owner can make the account for an address they do not own | Known limit, by decision |
| 4 | Medium | In production the web application started when told no proxy was in front of it | Fixed |
| 5 | Low | An invitation outlived the owner who made it | Fixed |
| 6 | Low | The API's description and its page were served in production | Fixed |
| 7 | Low | A link from another site could make a signed-in person's browser download, and write an audit entry in their name | Fixed |
| 8 | Low | A list could be asked to narrow itself by another workspace's set (no use shown) | Fixed |
| 9 | Low | A path number such as "²" failed the server (500) for a member | Fixed |
| 10 | Low | The audit log's protection holds against the application, not against the database's own account | Fixed: the services have an account of their own |
| 11 | Low | An owner can learn whether an address has an account on the installation | Known limit |
| 12 | Low | A package's connection is taken from the revision's record and not compared with the caller's connection | Known limit |
| 13 | Low | Someone who has left a workspace is still named on the work they did in it; three comments said otherwise | The comments corrected |
| 14 | Low | Asking the runner to list models again writes no audit entry and has no limit | Known limit |
| 15 | Low | Failed sign-ins and ended sessions are never removed; the cookie's name has no `__Host-` prefix; signing out ends one session | Known limit |
| 16 | High | `SELECT *` returned a column that is off limits (personal data, or excluded) into a task's result | Fixed |
| 17 | High | A name given by a `WITH` anywhere in a statement hid every real table of that name | Fixed |
| 18 | High | A table named with a schema or a database was taken for the scope's table of the same name | Fixed |
| 19 | High | A task's SQL could call any function: ones that run SQL given as text, read files, sleep, hold locks, end sessions, reach other servers | Fixed, by decision |
| 20 | High | MySQL ran what the parser read as a comment (`/*! ... */`), and obeyed a hint that lifts the time limit (`/*+ ... */`) | Fixed |
| 21 | High | A solver's SQL was checked only for being a read: it could read any table and any column | Fixed |
| 22 | High | A table's own name used as a value (its whole row) read columns that are off limits | Fixed |
| 23 | Medium | A database's error quoted a stored value, and the sentence was kept, shown and given back to a model | Fixed |
| 24 | Medium | SQL nested a few hundred deep failed a whole run; very long SQL took minutes to read | Fixed |
| 25 | Medium | A server set to read text values otherwise than the parser does would run what the checks took for text | Fixed |
| 26 | Low | A column that is off limits could be compared with another table's in what a query returns | Fixed |
| 27 | Medium | The row limit is applied after the driver has received every row | Fixed |
| 28 | Low | Opened read-only, SQLite still lets a statement attach another file; reachable only past the checks | Known limit |
| 29 | Low | A MySQL foreign key to a table of the same name in another database is read as a declared join | Fixed |
| 30 | Medium | The stored values of a column a person has just excluded or marked stay readable in the application until the graph is built again | Fixed |
| 31 | Medium | An evaluation does not keep marked columns' names from its solvers' models when the workspace says to | Fixed |
| 32 | Low | A note a person wrote on a column that is off limits is given to the designer's model, with the column's name | Fixed |
| 33 | Medium | A connection test says what answered at a port that is not a database, and the address a name resolved to | Fixed in part; the rest a known limit |
| 34 | Medium | A host or a network the installation allows is allowed on every port from 1,024 up, the product's own services among them if it covers them | Known limit; the guide says so |
| 35 | Low | When a statement on the platform database fails, what it bound could be written to a log | Fixed |
| 36 | Low | Two cloud metadata addresses are not among those always refused; site-local IPv6 passes | Fixed |
| 37 | Low | The platform database's address, with its password, is in the settings' printed form (nothing prints them) | Fixed |
| 38 | Low | The queue's password is an argument of its process when it starts | Known limit |
| 39 | Low | A connection's password that is also its account's name is shown as `***` where the name would be | Known limit |
| 40 | Low | A value searched for is in the reader's and the API's access logs | Fixed |
| 41 | Low | Saving a connection says whether a name resolves inside the installation's network | Known limit |
| 42 | Low | A sealed password is bound to its record's id and not to its host | Known limit |
| 43 | Low | On the third way of asking, a model's answer is taken from between the outermost braces of its reply | Known limit; the documents corrected |
| 44 | Low | A task with no neighbouring table is shown to its solver with its own tables alone | Known limit |
| 45 | Low | The web application put a connection's id from the page's address into the API's path unencoded | Fixed |
| 46 | Low | No content security policy and no permissions policy | Fixed |
| 47 | Low | The API's answers said nothing about being kept by a browser or a proxy | Fixed |
| 48 | Low | Characters that are not seen, or that turn the order of text round, were shown in SQL a person approves | Fixed in SQL and names; a known limit in stored values |
| 49 | Low | A person's name could hold such characters, or be another member's name | Fixed in part; the rest a known limit |
| 50 | Low | A page echoes the name of a table it was asked for, as text, into a sentence | Known limit |
| 51 | Medium | A backup is run as well as read: its dump runs as the database's own account | The guide and the script say so; a restore still runs as the owner |
| 52 | Medium | Every service connects to the platform database as its superuser | Fixed |
| 53 | Medium | The worker, the builder, the runner and the migration held the reader's token and did not use it | Fixed |
| 54 | Medium | Production accepted settings that are plainly unsafe | Fixed, but for three recorded |
| 55 | Medium | Development is the default, and a single log line the only notice | Fixed in part; by decision otherwise |
| 56 | Low | No service gave up the kernel's privileges | Fixed; memory limits a known limit |
| 57 | Low | One network for every service: the web application could reach the database and the queue, and the reader the internet | Fixed |
| 58 | Low | The runner writes the whole volume, graphs included | Known limit |
| 59 | Low | Anyone with the queue's password could command a worker | Fixed; one password for the queue a known limit |
| 60 | Low | Images are pinned by tag, and the build backend not at all | Fixed in part |
| 61 | Low | The files kept out of an image build were named only at the top of the repository | Fixed |
| 62 | Low | Copies of `deploy/.env`, and a backup written in the repository, were not ignored by git | Fixed |
| 63 | Low | CI's actions are pinned by tag | Known limit |
| 64 | Low | Nothing looked for known vulnerabilities in the dependencies | Fixed |
| 65 | Low | The Compose file's first lines said it had no TLS and no checks | Fixed |
| 66 | Low | A restore printed text from the manifest as it was, and bounds nothing it unpacks | Fixed in part |
| 67 | Low | `CLAUDE.md` names the owner's other projects; the commits name the owner | Mended: the names are removed, and the public repository starts from one commit |
| 68 | High | No limit on the size of a request: one caller could hold the API's memory | Fixed |
| 69 | High | A flood of sign-in attempts could take every connection to the platform database | Fixed |
| 70 | Medium | Comparing two revisions took longer by a cube of their lines, and any viewer could ask for it | Fixed |
| 71 | Medium | A pattern applied to a stored value took an hour on a megabyte of digits | Fixed |
| 72 | Medium | A pattern applied to a model's reply took hours on a reply of blank lines | Fixed |
| 73 | Medium | A PostgreSQL that stopped answering held a run, an evaluation or a check without end | Fixed |
| 74 | Medium | A MySQL grant on a pattern of many wildcards was never done being matched | Fixed |
| 75 | Medium | No bound on connections in a workspace, whose jobs share every worker with every other's | Fixed in part: 50, by decision |
| 76 | Medium | The check that every condition matters cost a query and a copy of the statement for each, without bound | Fixed |
| 77 | Medium | No bound on how much one cell of a result may hold | Fixed in part |
| 78 | Medium | A database whose columns all hold the same few values made a candidate join of every two of them | Fixed in part |
| 79 | Medium | A request whose provider reports no token count costs nothing against the monthly limit | Known limit, agreed in R6 |
| 80 | Medium | One thread serves every graph the reader has open, and a viewer can make it open one after another | Known limit |
| 81 | Low | A model's reply, and what an author's answer may hold, had no bound | Fixed in part |
| 82 | Low | Some fields of requests, and some counts, have no bound | Fixed in part |

### 1. A known person could be kept from signing in (high, fixed)

- **What:** failed sign-ins were counted for an email address from anywhere. Five wrong passwords and the next attempt, with the right one, was refused; refused attempts were not counted and only a success cleared the count, so five more every 15 minutes kept the person out for good. There was no way out but waiting.
- **Who:** an outsider who knows one address.
- **Shown:** on the running product, five wrong passwords for an account and then its right one: 429.
- **Fix** (`server/identity.py`, `recent_failures`): the limit a few mistakes reach is now for an email **from one caller's address**. Guessing from many addresses is held by a far higher limit for the email from anywhere (100, `GTF_SIGN_IN_ATTEMPTS_PER_EMAIL_ANYWHERE`), and the limit for one address (20) stands.
- **What it costs:** someone with many addresses gets up to 100 guesses at one account in 15 minutes where they had 5. Passwords are at least 12 characters and each check costs an Argon2id hash.
- **What is left:** 100 failures for one email from at least five addresses, every 15 minutes, still keep that person out. And where every caller is seen at one address (a proxy not counted, or Docker Desktop on one machine) the limits are shared, as before.
- **Tests:** `test_someone_elsewhere_cannot_keep_a_person_from_signing_in_with_a_few_wrong_passwords`, `test_guessing_one_persons_password_from_many_addresses_is_stopped_for_everyone`.
- **Tried after:** five wrong passwords from one address, then the right one from that address (429) and from another (200).

### 2. Requests sent together passed the limits (medium, fixed)

- **What:** the count was read, the password checked, and the attempt written afterwards. Requests sent at once all read the count before any wrote.
- **Fix** (`identity.one_at_a_time`): attempts that share an email address or a caller's address take turns, by a lock the database holds until the request's transaction ends. Invitation tokens likewise, by address.
- **Test:** `test_attempts_for_one_address_take_turns_so_that_requests_sent_together_are_counted`, on two real connections.
- **Tried after:** 40 wrong passwords for one account sent together: 5 answered 401 and 35 answered 429. It was not measured before the fix.

### 3. An owner can make the account for an address they do not own (medium, known limit)

An invitation is a link, and the product sends no mail. An owner can invite any address that has no account, open the link themselves and choose the password; they then hold the installation's account for that address, and the real person cannot accept an invitation to it. **An account made by invitation proves that someone had the link, not that they own the address.** Whoever runs the installation should not give access by email address on that basis (`gtf-admin add-member`, `create-workspace --owner`) without knowing who holds the account. Removing this needs proof of the address, which means sending mail. Decided on 9 December 2026 to record it. Since R16 (12 December 2026), where links by email are on, the real owner of the address can take the account back with "Forgot your password?", which ends every session of whoever held it; an invitation itself is still not sent by mail.

### 4. The web application started in production told that no proxy was in front (medium, fixed)

The API refused production with `GTF_FORWARDED_HOPS` at 0; the web application's own setting, `GTF_FRONTEND_FORWARDED_HOPS`, defaulted to 0 and nothing looked at it. Behind the proxy the guide describes, every caller would then have been counted as the proxy, and 20 failed sign-ins from anyone would have stopped everyone. The web application now reads `GTF_ENVIRONMENT` and refuses to start in production at 0, saying why (`frontend/caller-address.mjs`, `startFindings`). Tried: in production at 0 it did not start and gave the reason; at 1 it started.

### 5. An invitation outlived the owner who made it (low, fixed)

An owner could invite an address of their own as an owner, keep the link, and use it after being removed or made an editor. A person's open invitations are now withdrawn, each with its audit entry, when they are removed or stop being an owner (`server/people.py`). Test: `test_an_invitation_does_not_outlive_the_owner_who_made_it`.

### 6. The API's description and its page were served in production (low, fixed)

`/api/docs` loads scripts from another site and would run them on the application's own origin, beside a signed-in person's session. Neither it nor `/api/openapi.json` is served in production now. Tried: both answered 404 in production and 200 in development.

### 7. A download could be set off from another site (low, fixed)

Downloads are `GET`, which the check of where a changing request came from does not look at, and the session's cookie is sent when another site links to one. Each download writes an audit entry, so a link could write "downloaded" in a person's name. The application now sends a header with each download (`x-gtf-download`) and the API refuses one without it (`server/deps.py`); a link cannot set a header. Test: `test_a_download_is_given_only_when_the_application_asked_for_it`.

### 8, 9. A set named in a query; a number in a path (low, fixed)

The list of evaluations looked up a set named in the query before confirming it was the workspace's; the answer was the same either way, and one more edit could have made it differ. It is now confirmed first. And a path number is now ASCII digits only (`server/errors.py`, `path_number`): `"²"` is a digit to Python and not to `int`, and answered a member with a failure of the server.

### 10. Against the database's own account the audit log was not protected (low, fixed in part 5)

Fixed on 10 December 2026: the services no longer connect as that account. See findings 51 and 52. What follows was written when it was recorded.

Triggers refuse to update, delete or truncate the audit log, the usage lines and the prices. The services connect as the account that owns those tables, and that account can disable a trigger. So the protection holds against the application's code and everyone who uses the application, and not against someone who has the platform database's address and password. No injection of SQL was found in these areas. A second account for the services, which owns nothing, would remove this; decided on 9 December 2026 to record it. A restore also replaces the log with the backup's.

### 11 to 15. Recorded

- **11.** `POST /api/invitations/look` says whether the invited address has an account. Only an owner has a token to look with. It goes with finding 3.
- **12.** The three ids sent to the reader for a package come from the revision's stored place. No route writes that; the workers do. A worker's fault or an edit of the database could point a revision at another connection's package.
- **13.** The members page names a person only to members of a workspace they are in. Reviews, versions, edits, evaluations and checks name whoever did them, as the audit log does, also after that person has left. That is the workspace's own history and is kept; the comments that said such a person "is not named" were wrong and are corrected.
- **14.** Any owner can ask, as often as they like, for the runner to list each provider's models again. It changes nothing in a workspace.
- **15.** `sign_in_attempts` and ended sessions grow without being pruned. A site on a sibling name of the application's could set a cookie of the same name. Signing out ends the session it is done from and no other; `gtf-admin set-password` ends them all.

### 16 to 26. What a task's SQL may be

Shown with the product's own checks, by running each statement through them: every one passed all the static checks before the fixes. Nothing was found that writes to a connected database.

- **16. A star.** The check that keeps a query off columns that are off limits looked at columns named in the SQL. `SELECT * FROM customers` names none, and returned them all; so did a star inside a subquery or a `WITH` whose columns the outer query then used, and PostgreSQL's `TABLE customers`. An editor could put such values into a task's expected result, where every member reads them; an author model could by accident. A star now counts as reading every column of the tables it stands for (`engine/sql.py`, `Reading._read_stars`). `COUNT(*)` reads no column.
- **17. A `WITH` name.** Names given by `WITH` were gathered for the whole statement, and any table with one of those names was taken for no table. `SELECT s.token, (WITH secrets AS (SELECT 1 AS a) SELECT a FROM secrets) FROM secrets s` read a table outside the scope. A name now holds only where its `WITH` can be seen from, and a part of a `WITH` sees the parts before it and not itself (`names_a_cte`).
- **18. A schema.** Tables were compared by their last name. `other.orders` and `pg_catalog.pg_shadow` (behind a `WITH pg_shadow`) passed. A table named with a schema or a database is now never one of the scope's (`table_name`), `public.orders` among them: the connection is on one schema and its tables are known by their own names.
- **19. Functions.** The rule was called an allow-list and was one for statements only. PostgreSQL's `query_to_xml('SELECT ...')` runs its text as a query, whatever the scope says; `pg_read_file`, `LOAD_FILE` and `load_extension` read the server's files; `pg_sleep` and `GET_LOCK` hold a connection; `pg_terminate_backend` ends sessions; `dblink_exec` writes through another connection. **Decided on 9 December 2026: an allow-list.** A task's SQL may call the functions the parser knows by name (they compute a value from what they are given), less eight that speak of the server or the account or make rows without end, and about a hundred others by name (`_ALLOWED_BY_NAME`). Anything else is refused by the first check, naming the function: a customer's own functions among them, and a harmless one that is not yet listed. A variable of the session or the server (`@@datadir`), a function called by a qualified name, and a hint are refused too.
- **20. Comments that are not.** MySQL runs the inside of `/*! ... */`; a hint in `/*+ MAX_EXECUTION_TIME(4294967295) */` replaces the session's time limit. The parser read both as comments. SQL holding either is refused, wherever the characters are, a text value included.
- **21. A solver's SQL** now goes through the same two functions as reference SQL (`engine/solvers/run.py`, `run_written`): a read, of the scope's tables, of no column that is off limits. The advisory check that asks a solver with no tables shown uses it too, so there is again one place a solver's SQL is checked and run.
- **22. A whole row.** In PostgreSQL a table's name is its row: `SELECT c FROM customers c`, `row_to_json(c)`. With a subquery beside it the name was taken for one of the subquery's columns. It now reads every column of that table.
- **23. Error text.** PostgreSQL and MySQL quote the value a query stopped on (`invalid input syntax for type integer: "..."`). A failed query's sentence is kept with the task or the edit, shown to members and given back to the author model. For such failures the connectors now pass on a fixed sentence and the database's code, and nothing of what it said (`connectors/base.py`, `on_a_value`). Tried against the development PostgreSQL.
- **24. Size.** SQL is refused past 20,000 characters, and Python's own error for nesting too deep is a refusal of the SQL, not a failure of the run.
- **25. How a server reads text.** A session now has `standard_conforming_strings` on (PostgreSQL), and `NO_BACKSLASH_ESCAPES`, `ANSI_QUOTES` and `PIPES_AS_CONCAT` off (MySQL), so that it reads a query's text as the parser did.
- **26.** An equality between two tables' columns counted as a join wherever it stood, and a column that is off limits may be used to join. In what a query returns, such an equality says something of the values; it counts as a join now only in a join's condition or among the rows kept.

Tests: `engine/tests/test_sql_rules.py` (67 cases, each statement the review found), the scope check's own tests for a star, and the connectors' tests for error text. Tried in the product: an editor's edits with eight such statements were each refused by the right check, and a run of three tasks was still accepted.

### 27 to 29. Open and recorded

- **27.** Both drivers receive a query's whole result before the engine keeps the first rows of it. A statement that returns a great many rows fills the worker's memory until the time limit stops it. To be mended with the next part of the review.
- **28.** The engine's command line can be pointed at a SQLite file; the application never offers one. The checks refuse `ATTACH` and `PRAGMA`.
- **29.** To be mended with the next part.

### 27, 29 to 44. What is sent and what is kept

- **27. The row limit.** Both drivers received a query's whole result before the engine kept the first rows of it. Results are now read as they are asked for (`connectors/postgres.py`, `connectors/mysql.py`); on MySQL, where closing a result would read the rest, the connection is given up when more was waiting. Tried against the development databases: fifty million rows asked for and five kept, at once.
- **29.** A MySQL foreign key is read only when the table it points at is in the same database.
- **30. A column just marked off limits.** The graph holds a column's values until it is built again, and the application went on giving them to every member. From the decision on, a page of that column's values is refused and a search leaves it out (`server/routes/graph.py`, `Overlay.off_limits_now`). A change to the workspace's settings for recognising personal data, as against a person's decision about one column, still takes effect only at the next build: which columns the new rules would mark is not known until then.
- **31. An evaluation and "keep marked columns' names from the model".** A run and an edit hid the names; an evaluation showed them to every solver. It now reads the workspace's setting when it is taken up and hides them from the tables and the joins (`engine/evaluate.py`, `workers/evaluations.py`).
- **32.** With names kept from the models, a note on a column that is off limits is kept from the designer too.
- **33. What a connection test says.** A failed connection named the address a host had resolved to and quoted the first byte of whatever answered that was not a database. Neither is passed on now. **What is left:** a test still tells a port that answers from one that does not, and how long it took; a person who may add connections can learn which ports from 1,024 up are open on any host the checks allow, slowly, one test at a time and each in the audit log.
- **34. An allowed host is allowed on every port.** `GTF_ALLOWED_DATABASE_HOSTS` names hosts and networks, not ports. Naming the machine that runs Docker lets a connection be pointed at any port from 1,024 up on it; naming a network that covers the installation's own containers lets one be pointed at the platform's database, the queue or the reader. The checks cannot tell the product's own services from a customer's database. The guide now says to name single hosts and never a network that holds the installation.
- **35.** A statement that fails on the platform database is logged without what it bound (`dal/db.py`).
- **36.** Four cloud metadata addresses that are not link-local are refused whatever is allowed, and site-local IPv6 is private (`utils/addresses.py`).
- **37.** The platform database's address is kept out of the settings' printed form.
- **38.** The queue's password is on its server's command line as it starts. Looked for in the running container's process arguments, it was not there: the server rewrites them. It stands, as something a person with the machine could have seen at the start.
- **39.** A driver's message has the connection's password replaced by `***` wherever it appears. A password that is also the account's name is thereby shown to be so. Nothing bounds how short a connection's password may be; it is the customer's own.
- **40.** The line the web server writes for each request is kept, without what follows the question mark (`utils/logs.py`): a search carries the value searched for there.
- **41.** Saving a connection says "no address was found" for a name that does not resolve and "on a private network" for one that does, so an editor can learn which names exist inside the installation's network.
- **42.** A sealed password opens only for its own record, and is not bound to the host it is for. Someone who can write to the platform database (not the application, which asks for the password again when a host changes) could have the worker send a password to another server; a connected database's certificate is not checked.
- **43.** A model is asked for an answer in three ways; on the third, its answer is taken from between the outermost braces of its reply and then held to the schema, which refuses unknown fields. "Never parsed out of prose" was not true of that third way, and the documents now say what is done.
- **44.** During generation a solver is shown the task's tables among neighbours that hold a filtered value or join to them. A task with no such neighbour is shown its own tables alone, so that solver did not have to choose them. What was shown is recorded with the check.

### 68 to 82. Limits

What each attacker can make the installation spend. The second reviewer timed what they could on the project's own functions; each time below is theirs or mine, on this machine.

- **68. The size of a request.** The web application's forwarder and the API each read a request's whole body, and the API took its JSON apart, before anything else: before the session was looked at. A 50 MB body took the API almost a second of its loop and 290 MB of memory, and the web application held another copy. Now each refuses a body larger than 2 MiB: at once when the request says its size, and as soon as it passes the bound when it does not (`server/limits.py`, the forwarder's `bounded`). The proxy example does the same. Tried: a 50 MB request was refused in 0.06 s when it said its size and in 0.23 s when it did not.
- **69. A flood of sign-in attempts.** Finding 2's fix made each attempt wait its turn for an email address and a caller's address, holding a connection to the platform database while it waited; requests sent together could hold all fifteen. An IPv6 caller had as many addresses as they liked. Now an attempt that finds another under way is refused at once and waits for nothing; at most four passwords are checked at once in a process, and an attempt that cannot get a turn in two seconds is refused before it asks anything of the database; and an IPv6 caller is counted by their /64 network (`server/identity.py`). Tried, with one proxy counted: 300 attempts at once for one person from 300 addresses, of which 10 had their password checked and 290 were refused; a member's reads went on answering throughout; and the person then signed in from their own address.
- **70.** Two revisions are compared line by line, lines matched whole: eighteen hundred lines each, all different, in 2 ms, where `difflib.ndiff` took hours.
- **71.** The pattern for a number now cannot split a run of digits two ways: a megabyte took 0.02 s. And no value longer than any kept in the graph is looked at to decide a column's shape.
- **72.** A code fence is taken off a model's reply by hand, in no time whatever follows it.
- **73.** PostgreSQL's own time limit is the server's to keep. A server that did not keep it, or stopped answering, held the runner or the builder for every workspace. A query past its time limit and fifteen seconds is now cut from this side (`connectors/postgres.py`, `_Watchdog`), and fails as one that took too long. MySQL's driver had a time limit on reading already.
- **74.** A MySQL grant on a database pattern is matched by a loop that steps back at most to the last run of `%`: ten runs against sixty letters, at once.
- **75.** A workspace may have at most 50 connections (`GTF_MAX_CONNECTIONS_PER_WORKSPACE`), counted under a lock on the workspace. Decided on 10 December 2026. Tried: the 51st was refused, saying why. **What is left:** the queues are first come, first served across workspaces, so fifty connections' builds still wait their turn before another workspace's.
- **76.** The check that every condition matters is not carried out past 40 conditions, and so fails, saying why: a check that cannot be carried out counts as failed. A run's queries to a source are then bounded by its counts: at most 50 tasks, 4 drafts each, and for each draft the nine checks, 40 conditions and 3 solver runs.
- **77.** A query's result may hold at most a million characters; past that it is refused as too large to be a task's (`connectors/base.py`, `held_to_size`). **What is left:** the result is read before it is measured, so one very long cell is held once, for the length of its query's time limit.
- **78.** At most 5,000 pairs of columns that share values are proposed as joins in a build, the strongest, and at most 50,000 such pairs are read from the graph. **What is left:** a schema of thousands of tables of hundreds of columns is read whole.
- **79.** Recorded in R6 when the limit was agreed: a request whose provider reports no token count is counted as a request and costs nothing, and the page says how many there were.
- **80.** A graph is opened on the reader's one thread, three at a time; a viewer asking for four graphs in turn makes it open each again. The API gives up after 15 seconds.
- **81.** A model's reply larger than a megabyte is refused before it is read as JSON, and an author's question and SQL and a designer's title are held to what a person's edit may hold. These lengths are checked when the answer is validated and are not sent to the model: a provider that enforces a schema refused them. **What is left:** the time limit on a model's reply is per piece read, so a gateway that sends a byte now and then holds a request open.
- **82.** Ports, revision numbers and offsets in requests are bounded. **What is left:** the number of sets, versions, invitations and edits in a workspace is not, and some lists return every row (a workspace's connections, its members, a task's edits).

## Area 11: limits

Findings 68 to 82. **What held:** the bounds on a graph's build (5,000 queries, 5,000 values a column, 300,000 a connection, values of 200 characters, sampling past 200,000 rows, two hours); on a source query (30 s on the server, rows read as asked for, 500 kept); on a run (50 tasks, 3 repairs); on an evaluation (6 solvers); on a set and an archive (500 tasks); every paged list's page; a password's length before it is hashed (1,024); a search's words; every other pattern the second reviewer timed on a million characters.

## Area 7: text that is not the product's own is shown as text

Findings 45 to 50. **Holds**, against what was tried: no way was found to run script in a member's browser, send them off the application, or show the application inside another site's page.

## Area 12: what is shipped

Findings 51 to 67. **What held:** only the web application publishes a port, and only on this machine; the API's environment has no private key, no model setting and no volume; the reader has the volume read-only, its token and nothing else; images hold no secret, no repository history and no run output; the application's own processes run as accounts that are not root; CI runs on pull requests, not their targets, with a token that can only read.

## Area 1: nothing is written to a connected database, and a model's SQL is data

- **One statement, and a read.** Stacked statements with and without a semicolon, a second statement after a comment, writes inside `WITH`, `SELECT ... INTO`, `INTO OUTFILE`, locking reads, `EXPLAIN ANALYZE` of a write, `CALL`, `SET`, `PRAGMA`, `COPY`, `ATTACH`, `DO`: all refused (the second reviewer ran each through `sql.parse` and `sql.not_read_only`). **Holds.**
- **The session.** Read-only and time-limited on each connector, set for every new connection and read back; opening fails if it cannot be set. **Holds** (read; live tests for PostgreSQL and MySQL), with finding 20 closed and 27 open.
- **SQL the engine builds itself.** Seventeen hostile table and column names (quotes, semicolons, comment marks, a newline, 5,000 characters) and a hostile stored value were run through every query the SQLite connector builds: correct answers, and nothing broken out. Names are quoted for each dialect and values are bound. No SQL is built outside the connectors. **Holds.**
- **Whether an account can write** is read from its rights and never tried. **Holds** (read).
- **The scope and the columns that are off limits:** findings 16 to 22 and 26. **Holds after the fixes, against what was tried.** The function allow-list rests on the parser's knowledge of which functions only compute a value; see the known limits.
- **Every path that runs reference or solver SQL** parses it and applies these rules first: the checks, the check of a task's data, an evaluation, the advisory checks, a solver's run. **Holds.**

### 45 to 50. What is shown

Nothing was found that runs script in a member's browser. React writes every piece of text that is not the product's own as text; there is no `dangerouslySetInnerHTML`, no `eval`, no link built from what a database, a model or a person wrote, and no address to go to after signing in. Tried: markup that would run script if read as markup was put into a note on a table, a connection's name, a task set's name and note; the sets page, the graph's table page, the connections page and the audit log each showed it as text, and the page's title did not change.

- **45.** Eleven of the API client's calls put a connection's id from the page's address into the API's path as it was. Next keeps an encoded `/` encoded in a page's parameters, so no use was shown; one version of it that did otherwise would have turned the Delete button of a connection page into a request to another route. Each id is now encoded (`frontend/src/api/client.ts`).
- **46.** Pages now carry a content security policy: everything from the application's own origin, `frame-ancestors 'none'`, no plug-ins, forms only to itself. Inline script and style are allowed, since the framework writes some into every page; React's escaping stays the defence against script in text, and the policy is the limit on what such script could load or reach. And a permissions policy that asks for no camera, microphone or position. Tried: the pages work under it, with nothing in the console.
- **47.** The forwarder now marks each of the API's answers `Cache-Control: no-store` unless the API said otherwise.
- **48.** Characters that are not seen, or that make a browser show text in another order than it is in, are refused in SQL (`engine/sql.py`) and in a person's name. **What is left:** a stored value, or a name of a table or a column, is shown as the database holds it.
- **49.** **What is left:** two members may give the same name; the members page shows each one's address beside it, and the audit log names people by address.
- **50.** `…/graph/table?name=<text>` says the table `<text>` is not in this graph. It is text, never a link or markup, and a member is needed to make the link work.

### 51 to 67. What is shipped

- **51, 52. The platform database's account.** The services connected as the account that owns the platform's tables, and in the official PostgreSQL image that account is a superuser. So a fault that let someone run code in any service could run commands in the database's container and turn off what keeps the audit log from being changed. **Decided on 10 December 2026, and done:** the services connect as an account of their own, `gtf_app`, which the migration makes (or brings up to date) after every upgrade and gives the rights to read and write the rows of every table (`dal/accounts.py`). It owns nothing and is no superuser: it may add to the audit log, the usage lines and the prices but not change or remove them, may alter, drop or truncate no table, may run no program and read no file, and may make no role and nothing in the schema. In production a service connected as the owner or as a superuser refuses to start (`accounts.findings`, in the API's, the workers' and the admin command's checks). Tried: each service connected as `gtf_app`; a run, a review and the admin command worked; updating the audit log, turning off its triggers and running a program were each refused by the database for want of the right; a backup was made, the installation emptied and the backup restored, and the services read and wrote it. **What is left (51):** a restore runs a backup's dump as the tables' owner, who is a superuser, so a crafted backup can still run commands; the guide and `restore.sh` say to restore only a backup you made. Restoring without a superuser would remove this.
- **53.** Only the API is given the reader's token now; the migration is given the database's address and nothing more.
- **54. Production accepted:** a secret of sixteen characters that is guessed at once (`passwordpassword`, `1234567890123456`, a word with a few characters after it); a list of allowed hosts that covers this machine or a great part of every address; an application at `https://localhost` whose cookie was then sent without TLS; a data folder its group could open; a gateway to models, or a queue, reached without TLS on another machine; more proxies counted than there are; people's passwords of eight characters. Each is now refused, saying why. **Recorded:** the limits on sign-in attempts, how long a session lasts, and TLS to the platform database are not looked at.
- **55.** Development stays the default (decided in R7). A development start whose address is not this machine now says in its log that nothing has been checked.
- **56.** The product's services now drop every privilege of the kernel's and may not gain one (`cap_drop`, `no-new-privileges`). Tried: a build, a connection test and a run under it. **Recorded:** no service has a memory limit, so a graph at the cap held by the builder, the reader and a run at once is limited only by the machine; the guide gives the memory to allow.
- **57.** The database, the queue and the reader are now on a network of their own with no route out (`internal: true`), which the web application is not on. Tried: from the web application's container, the API was reachable and the database, the queue and the reader were not even named; from the reader's, no address outside answered. **What is left:** a container on the outer network can reach the API and write the address its sign-ins are counted against; every container there but the web application already holds the database's password.
- **58.** The runner needs to read graphs and write packages, and is given the whole volume to write. Frozen versions' hashes would show an altered package.
- **59.** A worker no longer takes commands from the queue (shut down, listen elsewhere, report on itself). One password still lets its holder send jobs and empty the queue; jobs are JSON, never code.
- **60.** The build backend is pinned. The base images and the `uv` binary are pinned by tag, not by digest: a tag republished changes what is built.
- **61, 62.** `.dockerignore` now leaves out settings files and backups wherever they are, and the engine's own run folders; `.gitignore` leaves out every copy of `.env` but the examples, and a backup's files. (A first version left out every folder named `runs`, which took the web application's pages for runs out of its image; CI's image build would have failed on it.)
- **63.** CI's actions are pinned by major tag. CI's token can only read, and no secret is given to a pull request.
- **64.** CI now audits the dependencies the product installs, Python (`pip-audit`, from the lock file, with hashes) and JavaScript (`npm audit`, moderate and above), on every push and once a week. Run on 10 December 2026: none found. **Not looked at:** the base images' own packages, and libraries carried inside wheels.
- **66.** A restore printed the manifest's description as it was; it now keeps letters, digits, spaces and commas. Nothing bounds the size of what a backup unpacks.
- **67.** `CLAUDE.md` names the owner's other projects, which the same file says not to put in tracked files, and every commit carries the owner's name and address. Mended on 11 December 2026, before the repository was made public: the names are removed from every tracked file, and the public repository starts from one commit of the reviewed tree.

## Area 2: secrets

- **A connection's password** is sealed with the public key when it is saved and opened only in a worker; changing a host, a port or an account needs it typed again; the audit entry says only whether it was replaced. **Holds** (read end to end by the second reviewer).
- **No secret in anything written.** Tried: the product was run with a marker in the platform database's password, the queue's, the reader's token, a model key, a gateway's address and a connection's wrong password; a connection was tested and built, and a run made. No marker, and neither the private key nor a good connection's real password, was in any service's log, any answer of the API, a dump of the platform database or a process's arguments. **Holds against what was tried**, with findings 35, 37 and 40 fixed and 38 and 39 recorded.
- **The queue** carries a job's name and one id; results are not kept. **Holds** (read).
- **The reader** answers only with its token, compared in constant time; an empty token refuses everything. **Holds** (read).

## Area 3: addresses from users

- **Checked when saved and again before use, and the checked address is what is connected to.** Tried in the product as an editor: 26 hosts that are the installation's own services, forms of the local address (`127.1`, `2130706433`, `0x7f.1`, `::ffff:127.0.0.1`, `localhost.`), the metadata address, and hosts carrying driver options were each refused. The second reviewer ran some sixty forms through the checker with a resolver of their own. **Holds**, with finding 36 fixed and 33, 34 and 41 as above.
- **Driver options cannot be passed through a field:** a database or account name holding `host=`, `?options=` or `sslmode=` stays one value. **Holds** (run through the drivers' own argument building).
- **A model's address** comes only from the runner's environment; a workspace names a model and nothing more. **Holds** (read).

## Area 8: customer data stays where it belongs

- **Rows only in packages.** The logs of a whole run held no SQL, no stored value and no prompt; a run's answer held no row and no path. Each check's sentence is kept and its data is not. **Holds**, with finding 23 (a database's own words quoting a value) fixed.
- **Columns that are off limits.** Not indexed when a graph is built; not in what the author or a solver is shown; not readable by a task's SQL after findings 16, 17 and 22; not given by the application once a person decides (30). **Holds after the fixes.**
- **Paths.** A package is found from three ids; a table or a column named by a caller is checked against the graph and never put in a path; nothing is removed outside the data folder; an archive's members are named from fixed words and ids. **Holds** (read).
- **A backup** is readable by its owner only, and its manifest holds no secret. **Holds.**

## Area 9: a solver never sees the answer

- **What reaches each model** was written down call by call by the second reviewer. A solver is given the dialect, the tables as text, and the question: no title, intent, outline, reference SQL, row, count of rows or check's sentence, in a run, an edit or an evaluation. **Holds.**
- **Only the author is given a failed check's sentence,** to repair a draft; a failure of solver agreement ends the attempts and is not fed back. **Holds.**
- **In an evaluation** the tables shown are chosen from the question alone, the same whichever tables the task reads. **Holds.**
- **No answer is kept from one asking to the next.** **Holds.**
- **Names of marked columns:** findings 31 and 32, fixed. **What a solver was shown in generation:** finding 44.

## Area 4: workspace isolation

**Rule:** everything belongs to a workspace; a person sees only workspaces they are in; one they are not in answers "not found", exactly as one that does not exist. Records reached through another record are confined to the workspace in the address.

- **Where enforced:** `server/access.py`, `membership`, called by every route under a workspace before anything else is read. Each nested record is compared with its parent where it is fetched (a run with its connection, an edit with its task, a version with its set, an evaluation with a connection of the workspace).
- **Held by:** `server/tests/test_every_route.py`, which reads the API's own description and, for each of its 87 routes:
  - as a member of another workspace, sends the request with real ids to the workspace and to one that does not exist, and requires the same answer;
  - as an owner of another workspace, names their own workspace with this one's real ids and with made-up ids, and requires the same answer;
  - does the same for ids in a body or a query (a set made for another's connection, another's tasks put into one's own set, lists narrowed by another's connection or set).
  A route added later is walked without the test being changed.
- **Second read:** no high or medium finding; findings 5, 8, 9, 12 and 13.
- **Result:** holds for every route.

## Area 5: roles

**Rule:** a viewer reads and changes nothing; some changes are an owner's alone; a workspace always has an owner; changing a role never adds a person.

- **Where enforced:** the role each route asks `access.membership` for; `server/people.py` for the last owner, which locks the workspace before counting the others.
- **Held by:** the same file. Every route that changes something is named there as an owner's or an editor's, and one that is in neither list fails the test. A viewer is answered 403 by every one of them, an editor by every owner's, and both by the owner's reads (the audit log).
- **Not a breach:** a member of any role can take themselves out of a workspace.
- **Result:** holds.

## Area 6: sign-in, sessions and invitations

- **Tokens.** A session's and an invitation's token is 32 random bytes, kept only as its SHA-256 and found by that, so a copy of the database gives none that can be used and there is no comparison to time. **Holds** (read).
- **Passwords.** Argon2id. A hash is checked whether or not there is an account, and the answer is the same for an unknown address, a wrong password and a disabled account. **Holds** (read; `test_identity.py`).
- **Every request** checks that the session has not ended, has not been idle too long, and that the account is not disabled. Disabling a person or setting their password removes their sessions in the same transaction. **Holds** (read).
- **The cookie** is `HttpOnly`, `SameSite=Lax`, and `Secure` unless the application is at localhost; production refuses an address that is not https. **Holds** (tried behind a proxy with TLS in slice R7).
- **Requests that change something** must carry the application's own origin, exactly; a missing origin and `null` are refused. The forwarder passes on six headers and never a caller's `X-Forwarded-For`. **Holds** (read; `test_routes.py`).
- **The limits on attempts:** findings 1, 2 and 4. Counting fails closed: if the count cannot be read, sign-in is refused. **Holds after the fixes.**
- **Invitations.** Used once, by a conditional write; the role is the invitation's, never the request's; a signed-in person accepts only for their own address; wrong, used, withdrawn and expired tokens answer the same, and are counted with failed sign-ins. **Holds**, with findings 3, 5 and 11.

- **Signing up and resetting a password by email (R16, added 12 December 2026).** Asking answers the same for every address and only records the request; the worker decides whether a link, a note or nothing is sent, so neither the answer nor its time says whether an account exists. A link's token is made by the worker, kept only as its hash, put in the mail and nowhere else, after `#` in the link, and sent by the page only in a request's body. Used once, by a conditional write; replaced by a later one; ended after `GTF_EMAIL_LINK_MINUTES`; every unusable token answers the same and is counted with failed sign-ins. Asking is limited per caller's address, and at most 3 mails an hour go to one address. A reset ends every session. The mail holds nothing the person wrote, so the form cannot be used to send a stranger's words. The mail server's password is given only to the short-jobs worker, sent only over TLS, and kept out of logs and findings (a test looks for a marker). **Holds** (`test_email_links.py`, server and worker; `tests/test_sign_up_by_email.py`).
- **The demo account (R15, added 12 December 2026).** Signed in to with no password: the account's password is random and told to nobody, and no answer holds one. It fails closed unless the account owns no workspace, is in at least one, and every one it is in has a spending ceiling; its sessions are limited per address and overall; it cannot leave its workspace or be sent a reset. An editor's rights are its rights: a visitor can delete or change what the demo workspace holds, and the owner restores it. **Holds** (`test_demo.py`).

## Area 10: the audit log

- **Every change in a workspace writes its entry in the transaction that makes it.** Read route by route by the second reviewer; the exception is finding 14, which changes nothing in a workspace. **Holds.**
- **The database refuses to update, delete or truncate it,** and the cost ledger likewise (`alembic/versions/0001`, `0017`; `test_audit_log.py`, `dal/tests/test_cost.py`). **Holds against the application; finding 10.**
- **An entry holds ids, counts, roles, names and lengths.** A note is recorded as how long it was. None holds a secret. **Holds** (read).
- **A download is always recorded, and only when the person asked for it:** finding 7.

## Known limits

Each stands for the reason given, and what would remove it is said.

| Limit | Why it stands | What would remove it |
|---|---|---|
| An account made by invitation does not prove its address (3, 11) | An invitation is a link an owner sends by hand; only sign-up proves an address, by mail (R16) | Sending invitations by mail too |
| Anyone can change what the demo workspace holds (R15) | The demo account is an editor, shared by everyone trying it | A demo that resets itself, or one workspace for each visitor |
| A mail server's account is as safe as its password, which the installation is given (R16) | Sending mail needs it | A mail service with keys that can only send |
| A person can still be kept out by 100 failures from five addresses every 15 minutes (1) | Any limit on guessing can be spent by someone else | A second factor, or a way for a signed-in person to be let past |
| Where every caller is seen at one address, the limits are shared | The address is all the product knows of a caller | Counting proxies rightly; production refuses the two wrong settings it can see |
| A restore runs a backup's dump as the tables' owner, a superuser (51) | Restoring makes the tables | Restoring as an owner that is no superuser; until then, restore only a backup you made |
| A revision's package is found from the revision's record alone (12) | Only the workers write that record | Comparing it with the caller's connection at each reading |
| Sign-in records are never removed (15) | Nothing prunes them | A scheduled removal of what is older than the window |
| The functions a task's SQL may call are those the parser knows, less a few, plus a list (19) | A parser's list of functions was not written as a list of safe ones. Each was looked at for the three databases; one that does harm and is known to the parser by name would pass | A list written out function by function for each database |
| A function that only computes can still be made to work hard (`REPEAT('x', 100000000)`) | Bounded by the time limit, not by the checks | Limits on memory in the database account itself |
| A harmless function that is not listed is refused (19) | The cost of an allow-list | Adding it to the list, with a test |
| A table named with its schema is refused, also the connection's own (18) | Tables are known by their own names | Accepting exactly the connection's schema |
| A connection test tells an open port from a closed one on any host the checks allow (33) | Connecting is what a connection does | A limit on tests for each person and hour |
| An allowed host or network is allowed on every port, the installation's own services among them if it covers them (34) | The setting names hosts, not ports | Entries that name a port; never naming a network that holds the installation, which the guide asks for |
| A change to how personal data is recognised hides nothing until the next build (30) | Which columns the rules would mark is worked out by a build | Working it out when the settings change |
| A name's existence inside the installation's network can be learnt by saving a connection (41) | The refusal says why | One sentence for both |
| A sealed password is not bound to its host (42) | It is bound to its record | Sealing the host with it |
| A model's answer may be taken from inside its reply (43) | Some models wrap what they are asked for in words | Refusing any reply that is not the answer alone |
| A solver may be shown a task's tables alone (44) | Some tables have no neighbour | Adding tables that have nothing to do with the task |
| Jobs are served first come, first served across workspaces (75) | One queue of each kind for the installation | A queue for each workspace, or a share of the workers for each |
| One very long cell is read before it is measured (77) | The size of a value is known when it is read | Asking the database for each value's length first |
| A schema of thousands of tables of hundreds of columns is read whole (78) | Its tables are what a graph is of | A bound on columns in a scope |
| A request with no token count costs nothing against the limit (79) | The product counts what providers report | Refusing a provider that reports none, under a limit |
| The reader opens graphs on one thread (80) | A graph store is used only on the thread that opened it | Readers in more than one process |
| A gateway that sends a byte now and then holds a request open (81) | The time limit is per piece read | A limit on the whole reply's time |
| Counts of sets, versions, invitations and edits, and some lists, are not bounded (82) | None was shown to be used | A bound on each |
| No service has a memory limit (56) | The machine's memory is the limit | Limits in the Compose file, with the memory a graph needs |
| The account's own rights are the last defence | The checks read SQL; they do not run it in a sandbox | An account that can only read the scope's tables, which the guide asks for |
