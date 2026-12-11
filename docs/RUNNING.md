# Running the application

**Status: written with platform slice P1 and extended with P2 on 8 December 2026, and tried as written. It covers what exists: sign-in, workspaces, roles, the application's frame, connections, their scope, their graph builds, reading a graph and deciding about it, the workspace's personal-data settings, runs (starting one, following it and carrying it on), tasks (reading, reviewing and downloading them), and a workspace's settings (members and invitations, models, run defaults, the audit log).** It is for development and for trying the product on one machine. For an installation other people use (TLS, the production setting, backup and restore, upgrading), see [DEPLOYMENT.md](DEPLOYMENT.md).

The engine's command line needs none of this. See the [README](../README.md).

## What runs

| Service | What it is | Reachable from |
|---|---|---|
| `web` | The web application | This machine, on the port you choose |
| `api` | The API | Only the `web` service |
| `db` | The platform's PostgreSQL: people, workspaces, sessions, the audit log | Only the `api` and `migrate` services |
| `migrate` | Runs at every start, brings the database's tables up to date, and exits | |
| `redis` | The job queue. Carries the id of a record from the API to the worker; nothing is kept on disk | Only the `api` and `worker` services |
| `worker` | Carries out short jobs: testing a connection. Connects to the databases people add, and is given the key that opens their passwords | Nothing; it connects outward |
| `reader` | Opens graphs and task packages read-only and answers the API's questions about them. Has the `stores` volume read-only and nothing else: no database address, no queue, no key | Only the `api` service |
| `runner` | Generates tasks, one run at a time. Reads graphs from the `stores` volume, checks each task against the connection's database, and writes each accepted task's package to the volume. Has the key, and is the only service given the models' address and key | Nothing; it connects outward, to databases and to the models |
| `demo-db`, `demo-seed` | Only with `--profile demo`: a made-up shop to connect to, and the one-off job that fills it and makes its read-only account. On a network of their own | The `api` (to check a connection's address), the `worker`, the `builder` and the `runner` |
| `builder` | Builds graphs, one at a time, and removes the graph files of deleted connections. Has the same key, and is the only service with the `stores` volume, where graphs are kept | Nothing; it connects outward |

A browser talks only to the web application, which forwards `/api` to the API. The platform's database is the product's own; it is never a database you connect the engine to.

## Try it: one command, and a database to connect to

For trying the product on one machine (docs/product/R12.md). `deploy/setup.sh` writes `deploy/.env` with fresh secrets and prints none of them; it refuses if the file exists. `--demo` also starts, beside the application, a made-up shop in PostgreSQL to connect to: the same rows as `examples/shop.sqlite`, filled again at each start.

```bash
deploy/setup.sh --demo
docker compose -f deploy/docker-compose.yml --profile demo up --build
docker compose -f deploy/docker-compose.yml exec api gtf-admin create-user --email you@example.com --name "You"
docker compose -f deploy/docker-compose.yml exec api gtf-admin make-demo --owner you@example.com --demo-db
```

`make-demo` makes the account "Try the demo" signs in as (`GTF_DEMO_ACCOUNT`, which `setup.sh --demo` set to `demo@example.com`), a workspace "Demo" that you own and it edits, with the connection below already in it, and a spending ceiling of 1 a month (docs/product/R15.md). Open `http://localhost:3000`: under the sign-in form, "Try the demo" signs in to that workspace with no password. Its spending has a ceiling, and with a limit a model with no price cannot be used, so set a price for each model the runner offers (`gtf-admin set-price`, below) before the demo can generate tasks.

To add the demo database's connection by hand instead, in a workspace of your own:

| Field | Value |
|---|---|
| Type | PostgreSQL |
| Host | `demo-db` |
| Port | `5432` |
| Database | `shop` |
| Schema | `public` |
| Account | `reader` |
| Password | `demo-reader` |
| Encryption | Off: the demo database offers no TLS |

That password is published on purpose and protects nothing: the data is made up, the database has no published port, and only the services that connect to people's databases can reach it. The account can only read, and the connection's test says so. Then press "Build the graph": every table starts ticked, and "Save and build" builds them. Open the graph when it is done. To generate tasks, give the installation a model first (below), and restart.

Production refuses to start with `demo-db` among the allowed hosts: the demo is for trying the product, never for an installation other people use.

## With Docker Compose, step by step

What `deploy/setup.sh` does, by hand:

```bash
cp deploy/.env.example deploy/.env
# Put two passwords and a token in deploy/.env: for the database, for the queue, and GTF_READER_TOKEN,
# which the API shows the reader. This prints one:
openssl rand -hex 24

docker compose -f deploy/docker-compose.yml build
# Make the pair of keys that connection passwords are sealed and opened with, and put the
# two lines it prints in deploy/.env in place of the empty ones:
docker compose -f deploy/docker-compose.yml run --rm --no-deps api gtf-admin new-secret-key

docker compose -f deploy/docker-compose.yml up
```

Without the keys the application starts and works, and refuses to save a connection. `GET /api/health` says whether a key is set (`sealing_ready`) and whether the queue answers (`queue_ready`).

Then make the first account and its workspace. The first account is made by whoever runs the installation; after that an owner invites people from Settings, Members, with a link to send them. Signing up, and choosing a new password by a link sent by email, are off unless the installation turns them on (below).

```bash
docker compose -f deploy/docker-compose.yml exec api gtf-admin create-user --email you@example.com --name "You"
docker compose -f deploy/docker-compose.yml exec api gtf-admin create-workspace --name "Analytics" --owner you@example.com
```

The first asks for a password, twice, of at least 12 characters. Open `http://localhost:3000` and sign in.

More people, and what else the command does:

```bash
docker compose -f deploy/docker-compose.yml exec api gtf-admin list
docker compose -f deploy/docker-compose.yml exec api gtf-admin add-member --workspace <id> --email b@example.com --role editor
docker compose -f deploy/docker-compose.yml exec api gtf-admin set-password --email b@example.com   # a forgotten password
# What a model costs, for a million tokens sent and received, in GTF_CURRENCY. Until set, its cost is "not known":
docker compose -f deploy/docker-compose.yml exec api gtf-admin set-price --provider ollama --model qwen3:8b --sent 0 --received 0
docker compose -f deploy/docker-compose.yml exec api gtf-admin prices
docker compose -f deploy/docker-compose.yml exec api gtf-admin --help
```

### Signing up, and a forgotten password, by email

Off by default (docs/product/R16.md). In `deploy/.env`, with a mail server that takes TLS:

```bash
GTF_EMAIL_LINKS=on        # "Forgot your password?" on the sign-in page, and links sent by email
GTF_SIGN_UP=open          # "Create one": anyone can sign up, and gets a workspace of their own
GTF_SIGN_UP_LIMIT=1       # that workspace's monthly limit and ceiling, in GTF_CURRENCY
GTF_SMTP_HOST=smtp.example.com
GTF_SMTP_PORT=465
GTF_SMTP_SECURITY=tls     # or starttls, usually on port 587
GTF_SMTP_USER=no-reply@example.com
GTF_SMTP_PASSWORD=...     # given to the worker that runs short jobs, and no other service
GTF_MAIL_FROM=no-reply@example.com
GTF_PUBLIC_ORIGIN=https://tasks.example.com   # every link starts with it
```

Restart (`up -d`). A link is sent by the worker; `docker compose -f deploy/docker-compose.yml logs worker` says for each request whether a link, a note or nothing was sent, and the kind of failure if the mail server refused, never its words. A workspace made by signing up has a limit that its owner can lower and only `gtf-admin set-ceiling --workspace <id> --amount <n>` can raise; with a limit, a model with no price cannot be used, so set prices first.

### Connecting to a database

A connection may name any database at a public address. One on a private network, or on the machine running Docker, is refused until the installation names it, so that the application cannot be used to reach its own database, its queue or anything else beside it. In `deploy/.env`:

```
GTF_ALLOWED_DATABASE_HOSTS=host.docker.internal, 10.2.0.0/16
```

`host.docker.internal` is the machine running Docker, as the worker sees it. An entry allows every port from 1,024 up on what it names, so name single hosts, and never a network that holds this installation's own containers. Restart after changing the file. A database there that offers no TLS needs the connection's encryption turned off; the test says "not encrypted" otherwise.

### The models that generate tasks

A run needs models, and only the runner is told which. In `deploy/.env`, for a local Ollama on the machine running Docker:

```
DEFAULT_PROVIDER=ollama
LOCAL_LLM_MODEL=qwen3:8b
```

or, for a LiteLLM gateway, `DEFAULT_PROVIDER=litellm` with `LITELLM_BASE_URL`, `LITELLM_API_KEY` and `LITELLM_DEFAULT_MODEL`. A role can have its own (`AUTHOR_PROVIDER`, `AUTHOR_MODEL`, and likewise for the designer, the solver and the describer). Restart the runner after changing them: it says which models it uses, and lists what each provider offers, when it starts. Until it has, or while a role has no model named, no run can be started and the application says why. These are the installation's own; an owner of a workspace chooses among what is offered in Settings, Models.

### Another port

The application refuses a request that changes something unless it comes from the address in `GTF_PUBLIC_ORIGIN`, so the port is set in two places that must agree. In `deploy/.env`:

```
GTF_PUBLIC_ORIGIN=http://localhost:3210
GTF_WEB_PORT=3210
```

If sign-in answers "That request did not come from the application", the address in the browser is not `GTF_PUBLIC_ORIGIN`. `http://127.0.0.1:3000` and `http://localhost:3000` are different origins.

### Stopping, and starting again from nothing

```bash
docker compose -f deploy/docker-compose.yml down        # stop; accounts and workspaces are kept
docker compose -f deploy/docker-compose.yml down -v     # stop and delete the platform database
```

The password in `deploy/.env` is used when the database is first made. Changing it afterwards does not change the database's own password; the API then cannot sign in to it. Start again from nothing, or change the password inside PostgreSQL as well.

## Without Docker

For working on the code. You need a PostgreSQL, Python with uv, and Node 24.

```bash
export GTF_DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/database
uv run alembic upgrade head
uv run gtf-admin create-user --email you@example.com --name "You"
uv run gtf-admin create-workspace --name "Analytics" --owner you@example.com
GTF_FORWARDED_HOPS=1 uv run uvicorn --factory graph_task_factory.server.app:create_app --port 8000

# In another terminal
cd frontend && npm ci && npm run dev
```

The frontend looks for the API at `GTF_API_URL` (default `http://127.0.0.1:8000`) and listens on `PORT` (default 3000). Every setting is described in `.env.example`.

## What to know

- **This page is for trying the product on your own machine,** where `GTF_ENVIRONMENT` is `development` and nothing about the configuration is checked. For an installation other people use, set it to `production`: each service then refuses to start on an unsafe configuration. `docker compose -f deploy/docker-compose.yml run --rm --no-deps api gtf-admin check-config` says what it would refuse.

- **Whose address a failed sign-in is counted against.** Past 20 failures from one address in 15 minutes, that address is refused. Under Docker Desktop, every caller reaches the web application from the same address, Docker's own, so that limit is shared by everyone on the machine. The limit of 5 for one email address is for that address from one caller's address, so there it is shared too: five wrong passwords for an account, from anyone on the machine, refuse that account to everyone on it for 15 minutes. On a server, put a reverse proxy in front that passes the caller's address on and set `GTF_FRONTEND_FORWARDED_HOPS=1`.
- **Cookies are marked Secure unless the origin is localhost.** Opened over plain HTTP at any other name, sign-in will appear to work and the next page will ask you to sign in again. Use `localhost`, or TLS.
- **The API is run with `GTF_FORWARDED_HOPS=1`** because it is behind the web application. Run by itself and reached directly, leave that at 0.
- **`deploy/.env` holds passwords and the private key.** It is ignored by git and is never sent to an image build. Whoever has the private key can read every stored connection password; if it is lost, each connection's password has to be entered again. Changing the key is not built yet.
- **Graphs are on the `stores` volume,** and hold values copied from connected databases. `down -v` deletes them with the platform database. A graph can always be built again from its connection; nothing else is kept only there.
- **A build that stays "queued"** is waiting for the builder, which builds one graph at a time (`GTF_BUILDER_CONCURRENCY`). Each build holds a whole store in memory, about 340 MB at the cap on values. A builder that starts sends itself every build still waiting, so one lost with the queue is found then.
- **A run that stays "queued"** is waiting for the runner, which carries out one at a time (`GTF_RUNNER_CONCURRENCY`). A run whose runner stops is shown as interrupted after two minutes without a sign of life, and is carried on, from what it had stored, when a runner next starts or when an editor asks.
- **Task packages are on the `stores` volume too,** under `packages/`, and hold rows from connected databases. They go with a deleted connection, and with `down -v`.
- **A test that stays "queued"** means no worker took it. After a minute it is shown as failed with that reason. Look at `docker compose ... logs worker`.
- **Without Docker, connections need three more things:** a Redis and `GTF_QUEUE_URL` naming it, the two keys in the environment (the public one for the API, both for the worker), and a worker: `uv run celery -A graph_task_factory.workers.main:app worker --queues=celery`. Building a graph needs a second one with a data directory: `GTF_DATA_DIR=/some/folder uv run celery -A graph_task_factory.workers.main:app worker --queues=builds --concurrency=1`. Generating tasks needs a third, on the same folder, with the models' settings in its environment: `GTF_DATA_DIR=/some/folder DEFAULT_PROVIDER=ollama uv run celery -A graph_task_factory.workers.main:app worker --queues=runs --concurrency=1`.
