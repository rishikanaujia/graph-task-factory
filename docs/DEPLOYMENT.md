# Deploying the application

**Status: written with slice R7 on 9 December 2026. Each step was tried as written on one machine (macOS with Docker Desktop) unless it says otherwise; "What was not tried" at the end lists what was not.** It is for whoever runs an installation that other people use. To try the product on your own machine, see [RUNNING.md](RUNNING.md), which also says what each service is.

An installation is one machine running Docker Compose: the web application, the API, three workers, a reader, PostgreSQL and a queue. People reach it through a proxy that holds the certificate.

## 1. What it needs

Not `deploy/setup.sh --demo` or the `demo` profile: they are for trying the product, and production refuses an installation that allows the demo database.

- **One machine with Docker and Docker Compose,** and this repository on it.
- **A name that resolves to it, and a certificate for the name.** The proxy in section 4 can get one by itself.
- **Models:** a LiteLLM gateway, or a local Ollama model. Without one, graphs can be built and read, and no task can be generated.
- **Memory.** No service has a memory limit in the Compose file; the machine's memory is the limit. A graph is held whole in memory by whoever has it open: about 340 MB at the cap on stored values. The builder holds one at a time, the reader three by default, a run one. Beyond that are PostgreSQL, the queue and the services themselves. 4 GB for the installation is a guess that leaves room; a local model needs its own on top.
- **Disk.** Graphs are small beside their memory (a million stored values is about 45 MB). Task packages hold a result each, of at most a few hundred rows. The platform database grows with the audit log and with what runs keep of each attempt.
- **A disk that is encrypted,** under Docker's volumes. Graphs and task packages hold values and rows copied from the databases people connect. The product cannot see whether the disk is encrypted and does not check.

## 2. What to keep safe, somewhere other than the machine

`deploy/.env` holds everything secret. **It is not in a backup.** Keep a copy where few people can read it.

| In it | If it is lost | If someone else has it |
|---|---|---|
| `GTF_SECRETS_PRIVATE_KEY` | Every connection's password has to be typed again by someone who knows it. Nothing else is lost | They can open every stored connection password, given the database or a backup |
| `GTF_SECRETS_PUBLIC_KEY` | It can be made again from the private key | Nothing: it can only seal |
| `GTF_PLATFORM_DB_PASSWORD` | Change it (section 9) | With access to the database's network, the whole platform database as its owner and superuser, and commands on its machine |
| `GTF_APP_DB_PASSWORD` | Change it (section 9) | With access to the database's network, the rows of the platform's tables; not the audit log's past, and nothing on its machine |
| `GTF_REDIS_PASSWORD`, `GTF_READER_TOKEN` | Change them (section 9) | With access to the machine's network: sending jobs; reading graphs and task packages |
| `LITELLM_API_KEY` | Get another from the gateway | Spending on the gateway |

The key that seals passwords cannot be changed yet. Treat the private key as you would the passwords it protects.

## 3. First installation

```bash
cp deploy/.env.example deploy/.env
chmod 600 deploy/.env
```

In `deploy/.env`:

```
GTF_ENVIRONMENT=production
GTF_PUBLIC_ORIGIN=https://tasks.example.com     # exactly what will be in the browser's address bar
GTF_WEB_PORT=3000
GTF_FRONTEND_FORWARDED_HOPS=1                    # the proxy of section 4 is in front
GTF_PLATFORM_DB_PASSWORD=...                     # openssl rand -hex 24, for each of these four
GTF_APP_DB_PASSWORD=...                          # the services' own account, which owns nothing
GTF_REDIS_PASSWORD=...
GTF_READER_TOKEN=...
```

and the models (section 6). Then:

```bash
docker compose -f deploy/docker-compose.yml build

# The pair of keys. Paste the two lines it prints into deploy/.env, and copy the file somewhere safe now.
docker compose -f deploy/docker-compose.yml run --rm --no-deps api gtf-admin new-secret-key

# The database, and its tables.
docker compose -f deploy/docker-compose.yml up -d db
docker compose -f deploy/docker-compose.yml run --rm migrate

# What would stop each service starting. Each prints every reason and exits 1 if there is one.
docker compose -f deploy/docker-compose.yml run --rm --no-deps api gtf-admin check-config
for s in worker builder runner reader; do
  docker compose -f deploy/docker-compose.yml run --rm --no-deps $s python -m graph_task_factory.workers.check $s
done

docker compose -f deploy/docker-compose.yml up -d
docker compose -f deploy/docker-compose.yml ps       # every service running; api, reader, web, db, redis healthy
```

**Run the checks before the first start, and after the database is up.** `check-config` asks the database which migration it is at; with no database running it says it could not ask.

**With `production`, a service on an unsafe configuration does not start.** It prints every reason, with no secret in any of them, and exits. Docker then starts it again and it refuses again, so its log repeats the reasons; the web application waits for the API and does not start either. `docker compose -f deploy/docker-compose.yml logs api` says why. What is refused: an address that is not `https`; a database password, queue password or reader token that is missing, shorter than 16 characters or a well-known word; a sealing key that is missing or is not the pair of the other; a folder for graphs that is missing or that every account on the machine can open; tables that are not at this version's migration.

Then the first person and their workspace. After this, an owner invites people from Settings, Members; or, if the installation allows it, people sign up themselves (below).

```bash
docker compose -f deploy/docker-compose.yml exec api gtf-admin create-user --email you@example.com --name "You"
docker compose -f deploy/docker-compose.yml exec api gtf-admin create-workspace --name "Analytics" --owner you@example.com
```

**Signing up and resetting a password by email** are off unless `GTF_EMAIL_LINKS=on` and `GTF_SIGN_UP=open` are set, with a mail server (docs/RUNNING.md, docs/product/R16.md). In production the worker refuses to start with links on and any mail setting missing, or `GTF_PUBLIC_ORIGIN` not at `https`. Only the worker on the short-jobs queue is given `GTF_SMTP_PASSWORD`. Anyone who signs up gets a workspace whose monthly limit has a ceiling of `GTF_SIGN_UP_LIMIT`; raise one with `gtf-admin set-ceiling`. With a limit, a model with no price is refused, so set prices before opening sign-up. A demo account (`GTF_DEMO_ACCOUNT`, `gtf-admin make-demo`, docs/product/R15.md) may be offered in production too, on a database of its own: production still refuses R12's `demo-db`.

**An account made by invitation proves that someone had the link, not that they own the address:** an invitation is not sent by the product. Before giving access by email address with `gtf-admin add-member` or `create-workspace --owner`, know who holds that account. This and the other known limits are in [SECURITY_REVIEW.md](SECURITY_REVIEW.md).

And what the models cost, so that cost is known and a workspace's monthly limit can be used (section 6).

## 4. TLS: a proxy in front

The web application listens on this machine only (`127.0.0.1`, on `GTF_WEB_PORT`). People reach it through a proxy that holds the certificate. The product ships none; use the one you have, or Caddy with [`deploy/Caddyfile.example`](../deploy/Caddyfile.example), which gets and renews a certificate by itself when the name resolves to the machine and ports 80 and 443 reach it.

Whatever the proxy:

- It forwards everything to `127.0.0.1:<GTF_WEB_PORT>` and passes the `Host` header on.
- It adds the caller's address to `X-Forwarded-For`, and **`GTF_FRONTEND_FORWARDED_HOPS` is the number of proxies in front**: 1 for one. In production the web application refuses to start at 0. Failed sign-ins are counted against an address, and refused past 20 in 15 minutes. Too low, and every person shares the proxy's address and one person's mistakes lock everyone out; too high, and a caller can make an address up.
- `GTF_PUBLIC_ORIGIN` is the address people type, with `https` and with the port if it is not 443. A request that changes something is refused from any other origin, and sign-in answers "That request did not come from the application" when the two differ.
- The application sets `X-Content-Type-Options` and `Referrer-Policy` itself. `Strict-Transport-Security` is the proxy's to add; the example does.

A request larger than 2 MiB is refused by the application; a proxy can refuse it first (the example does).

Cookies are sent only over TLS. Opened over plain HTTP, sign-in appears to work and the next page asks again.

## 5. Connecting databases

- **Give each connection an account that can only read.** The product never writes to a connected database; the connection's test says whether the account could, read from its rights and never tried.
- **Connections are encrypted unless a person turns that off** for a database that offers no TLS.
- **A database at a public address needs nothing more.** One on a private network, or on the machine itself, is refused until the installation names it in `GTF_ALLOWED_DATABASE_HOSTS` (host names, addresses and networks, separated by commas), so that the application cannot be used to reach its own database or anything beside it. Name single hosts, and as few as will do. **An entry allows every port from 1,024 up on what it names:** never name a network that holds this installation's own containers or the machine's other services, since a connection could then be pointed at the platform's database, the queue or the reader.
- **Which columns hold personal data** is decided by each workspace in Settings, Personal data, and applied when a graph is built. Their values are never stored, sent to a model or used in a task.

## 6. Models, and what they cost

Only the runner is given the models' address and key. In `deploy/.env`, a gateway:

```
DEFAULT_PROVIDER=litellm
LITELLM_BASE_URL=https://...
LITELLM_API_KEY=...
LITELLM_DEFAULT_MODEL=...
```

or a local model on the machine: `DEFAULT_PROVIDER=ollama` and `LOCAL_LLM_MODEL=...`. A role can have its own (`AUTHOR_PROVIDER`, `AUTHOR_MODEL`, and likewise the designer, the solver and the describer). Restart the runner after changing them.

**What leaves the installation.** With a gateway, the names of tables and columns, stored values of columns not marked as personal data, and questions go to the gateway's models. With a local model nothing does. An owner can set "Keep everything on this installation" in Settings, Models, and a run that would use any other model is then refused.

**Prices.** Cost is this product's count of tokens at prices you enter; it is not the provider's bill. Until a model has a price its cost is shown as "not known", and a workspace with a monthly limit cannot use it.

```bash
docker compose -f deploy/docker-compose.yml exec api gtf-admin set-price --provider litellm --model <name> --sent 2.50 --received 10
docker compose -f deploy/docker-compose.yml exec api gtf-admin prices
```

Amounts are for a million tokens, in `GTF_CURRENCY`. A local model can be given 0 and 0.

## 7. Backing up, restoring, and checking

```bash
deploy/backup.sh /backups/2026-12-09        # a new or empty folder
```

It stops the builder, the runner and the worker, dumps the platform database, archives the volume of graphs and tasks, writes a manifest with a checksum of each file, and starts the three again. People can read and review throughout; a run or a build that was under way is found interrupted and carried on. On a small installation it took 11 seconds.

**A backup holds customer data** (graphs, task packages with result rows) and every connection's password, sealed. It is not encrypted by the script. Write it to storage that is encrypted and that few people can read. **It does not hold `deploy/.env`:** keep that separately (section 2), or the backup restores everything but the ability to open a stored password.

For a scheduler, once a night:

```
0 2 * * * cd /srv/graph-task-factory && deploy/backup.sh /backups/$(date +\%F) >> /var/log/gtf-backup.log 2>&1
```

Removing old backups is yours to arrange. Nothing here deletes one.

**Restoring** is into an installation that holds nothing: a new machine with this repository and the same `deploy/.env`, or this one after `docker compose -f deploy/docker-compose.yml down -v`, which deletes what it holds.

```bash
deploy/restore.sh /backups/2026-12-09
docker compose -f deploy/docker-compose.yml up -d
```

**Restore only a backup you made, kept where nobody else could change it.** A backup is not data alone: its database dump is run as the platform database's own account and can do whatever that account can, and its archive is read by the services as graphs and tasks. The checksums show that a backup was not damaged since it was made; they do not show where it came from, since whoever could alter the files could alter the manifest.

Before it writes anything it checks the two files against the manifest, refuses a backup made by a newer version than this one, and refuses an installation that is running or that holds any table or file. Then it restores, brings the tables to this version's migration, and runs the check below. A backup from an older version is restored and migrated forward.

**Is the data whole?** At any time, and writing nothing:

```bash
docker compose -f deploy/docker-compose.yml exec builder python -m graph_task_factory.workers.verify_data
```

It says whether every connection's graph is on disk and opens, every task revision's package is there and reads, and every task of every frozen version still has the content its version recorded. It exits 1 and names what is wrong, by ids, if anything is. A missing graph is built again from its connection; a missing or altered package is not recoverable but from a backup.

**Try a restore before you need one,** on another machine, and open the application there.

## 8. Upgrading

**From a version before 10 December 2026:** add `GTF_APP_DB_PASSWORD` to `deploy/.env` (`openssl rand -hex 24`) before starting the new version. The services then connect as an account of their own, which the migration makes, and no longer as the tables' owner. Without it, Docker Compose refuses to start and names the setting.

```bash
deploy/backup.sh /backups/before-upgrade
git pull                                                   # or fetch the version you want
docker compose -f deploy/docker-compose.yml build
docker compose -f deploy/docker-compose.yml up -d          # the tables are migrated before the API starts
docker compose -f deploy/docker-compose.yml run --rm --no-deps api gtf-admin check-config
docker compose -f deploy/docker-compose.yml exec builder python -m graph_task_factory.workers.verify_data
```

Read the new `deploy/.env.example` for settings that were added.

**Going back** to the version before is restoring the backup made before the upgrade into that version: check that version out, `down -v`, `build`, `deploy/restore.sh`. A database that a newer version has migrated is not read by an older one, and what was done after the backup is lost.

## 9. Changing a secret

The token, the queue's password and the database's password were each changed on a running installation, the last by sending `ALTER ROLE` to `psql`; `\password`, below, is `psql`'s own way of doing the same without the password being typed on a command line.

- **A person's password:** `docker compose -f deploy/docker-compose.yml exec api gtf-admin set-password --email b@example.com`. It ends their sessions.
- **The reader's token, and the queue's password:** change the value in `deploy/.env`, then `docker compose -f deploy/docker-compose.yml up -d`. The services that use it are made again. Jobs that were in the queue are lost with it: a connection test shows as not picked up, a build or a run as interrupted, and each is carried on or asked for again.
- **The services' account's password** (`GTF_APP_DB_PASSWORD`): change it in `deploy/.env`, then `up -d`. The migration, which runs at every start, sets it before the services start.
- **The tables' owner's password** (`GTF_PLATFORM_DB_PASSWORD`), in two places, in this order:
  1. Inside PostgreSQL: `docker compose -f deploy/docker-compose.yml exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`, then `\password gtf`, which asks for it twice and keeps it out of the shell's history.
  2. The same value as `GTF_PLATFORM_DB_PASSWORD` in `deploy/.env`, then `up -d`.

  With only the second done, the migration cannot reach the database, and nothing else starts.
- **The key that seals connection passwords** cannot be changed yet.

## 10. What to watch

- `docker compose -f deploy/docker-compose.yml ps`: every service running; `api`, `reader`, `web`, `db` and `redis` healthy.
- `GET /api/health` on the application's address: `status`, whether the sealing key is set (`sealing_ready`) and whether the queue answers (`queue_ready`). It needs no session and names nothing.
- The logs: `docker compose -f deploy/docker-compose.yml logs --since 1h api worker builder runner reader`. They are written to hold no password, no key and no row from a connected database; the security review (roadmap slice R8) is where that is checked.
- Disk under Docker's volumes, and the size of the backups.
- A build or a run that stays "queued" is waiting for the builder or the runner, which each do one thing at a time (`GTF_BUILDER_CONCURRENCY`, `GTF_RUNNER_CONCURRENCY`).
- Settings, Audit log, in each workspace: who did what. Settings, Cost: what model work came to against the limit.
- The check of data (section 7), after anything that touched the disk.

## 11. Removing an installation

```bash
docker compose -f deploy/docker-compose.yml down -v
```

deletes the platform database, the graphs and the task packages. Then destroy `deploy/.env` and every copy of it, and every backup: each backup holds customer data and sealed passwords, and the file holds the key that opens them. Tell the owners of the connected databases that the accounts given to this installation can be removed.

## What was not tried

- **Linux.** Everything was run on macOS with Docker Desktop. The scripts are plain `sh` and use `sha256sum` where it exists.
- **A real certificate, and a name on the internet.** The proxy example was tried with a certificate Caddy made for itself, at a name resolved by hand, on a port other than 443. Getting a certificate from a public authority was not.
- **Restoring onto another machine.** The backup was restored onto the same machine after everything was deleted.
- **The scheduler line.**
- **A gateway.** The models in every trial were a local Ollama model.
- **An upgrade between two released versions.** There has been one version. The steps are the ones each slice's trial followed.
