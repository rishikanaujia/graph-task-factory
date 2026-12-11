#!/usr/bin/env bash
# Make deploy/.env for trying the product with Docker Compose, with fresh secrets (docs/product/R12.md).
#
#   deploy/setup.sh            the platform's settings: three passwords, the reader's token, the key pair
#   deploy/setup.sh --demo     the same, and the demo database (docker compose --profile demo)
#
# It never prints a secret: only the names of the settings it filled in. It refuses if deploy/.env
# exists, and changes no other file. It builds the API's image to make the key pair, and starts nothing.
# For an installation other people use, follow docs/DEPLOYMENT.md instead: production refuses the demo.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
env_file="$here/.env"
example="$here/.env.example"
# How the key pair is made. Replaced in this script's test, which has no Docker.
keys_command="${GTF_SETUP_KEYS_COMMAND:-docker compose -f $here/docker-compose.yml run --rm --no-deps -T api gtf-admin new-secret-key}"
build_command="${GTF_SETUP_BUILD_COMMAND:-docker compose -f $here/docker-compose.yml build api}"

demo=0
for arg in "$@"; do
  case "$arg" in
    --demo) demo=1 ;;
    -h | --help)
      sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "setup: unknown argument $arg (see --help)" >&2
      exit 2
      ;;
  esac
done

if [ -e "$env_file" ]; then
  echo "setup: $env_file exists, and is left as it is. To start again, move it away first." >&2
  exit 1
fi
command -v openssl > /dev/null || { echo "setup: openssl is needed to make the secrets" >&2; exit 1; }

# The file holds secrets from its first byte: only its owner may read it.
umask 077
cp "$example" "$env_file"
chmod 600 "$env_file"
finished=0
# A file this script made and did not finish is removed: a half-made one would be taken for a good one.
trap '[ "$finished" = 1 ] || rm -f "$env_file"' EXIT

filled=()
# Put VALUE after NAME= in the file, where the example leaves NAME empty, or at its end. The value is passed
# through the environment, never on a command line another account could read.
set_value() {
  local name="$1"
  SETUP_NAME="$name" SETUP_VALUE="$2" awk '
    BEGIN { name = ENVIRON["SETUP_NAME"]; value = ENVIRON["SETUP_VALUE"]; done = 0 }
    $0 == name "=" && !done { print name "=" value; done = 1; next }
    { print }
    END { if (!done) print name "=" value }
  ' "$env_file" > "$env_file.new"
  mv "$env_file.new" "$env_file"
  filled+=("$name")
}

for name in GTF_PLATFORM_DB_PASSWORD GTF_APP_DB_PASSWORD GTF_REDIS_PASSWORD GTF_READER_TOKEN; do
  set_value "$name" "$(openssl rand -hex 24)"
done
if [ "$demo" = 1 ]; then
  set_value GTF_DEMO_DB_PASSWORD "$(openssl rand -hex 24)"
  set_value GTF_ALLOWED_DATABASE_HOSTS demo-db
  set_value GTF_DEMO_ACCOUNT demo@example.com
fi

# The key pair: made by the application itself, in its image, which Compose builds with the settings above.
echo "setup: building the API's image to make the key pair (this can take a few minutes the first time)"
$build_command > /dev/null
keys="$($keys_command)"
public="$(printf '%s\n' "$keys" | sed -n 's/^GTF_SECRETS_PUBLIC_KEY=//p')"
private="$(printf '%s\n' "$keys" | sed -n 's/^GTF_SECRETS_PRIVATE_KEY=//p')"
if [ -z "$public" ] || [ -z "$private" ]; then
  echo "setup: the key pair could not be made; $env_file is removed" >&2
  exit 1
fi
set_value GTF_SECRETS_PUBLIC_KEY "$public"
set_value GTF_SECRETS_PRIVATE_KEY "$private"
finished=1

echo "setup: wrote $env_file, readable by you only, with: ${filled[*]}"
echo "setup: no model is set. To generate tasks, add a provider and its key there; see docs/RUNNING.md."
if [ "$demo" = 1 ]; then
  echo "setup: next, docker compose -f deploy/docker-compose.yml --profile demo up --build"
  echo "setup: then make your account, and the demo's account and workspace, as docs/RUNNING.md says."
else
  echo "setup: next, docker compose -f deploy/docker-compose.yml up --build"
fi
