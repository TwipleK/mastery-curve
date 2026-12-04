#!/usr/bin/env bash
# Save a new Riot API key for the crawler. The running container notices within ~30 s.
#   on the server:      ~/projects/mastery-curve/deploy/set-key.sh RGAPI-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
#   from your Windows PC: ssh homeserver "~/projects/mastery-curve/deploy/set-key.sh RGAPI-..."
set -euo pipefail
cd "$(dirname "$0")/.."
key="${1:-}"
if [ -z "$key" ]; then read -r key; fi
key="$(printf '%s' "$key" | tr -d '[:space:]')"
if ! [[ "$key" =~ ^RGAPI-[0-9a-fA-F-]{36}$ ]]; then
  echo "That does not look like a Riot API key (expected RGAPI-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx)." >&2
  exit 1
fi
umask 077
printf 'RIOT_API_KEY=%s\n' "$key" > .env.tmp
mv -f .env.tmp .env
code=$(curl -s -o /dev/null -w '%{http_code}' -H "X-Riot-Token: $key" \
  https://euw1.api.riotgames.com/lol/status/v4/platform-data || echo "?")
case "$code" in
  200) echo "Key saved and accepted by Riot - the crawler restarts with it within ~30 s." ;;
  401) echo "Key saved. Riot does not know it yet (new keys can take a minute) - the crawler keeps retrying." ;;
  *)   echo "Key saved. Riot answered HTTP $code - the crawler keeps retrying." ;;
esac
