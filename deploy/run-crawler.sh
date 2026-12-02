#!/usr/bin/env bash
# Keeps the crawler running forever inside the container:
#  - resumes automatically after restarts / reboots (state lives in data/crawl.sqlite)
#  - when the API key is rejected (exit code 3) it waits until .env changes (deploy/set-key.sh) or 15 min pass,
#    then tries again - so a fresh key is picked up within ~30 s and a just-generated key that is not active yet
#    is simply retried
#  - docker stop -> creates data/STOP_NOW so the crawler saves its state and exits cleanly
cd /app || exit 1
mkdir -p data
child=0
stamp() { date '+%F %T'; }
on_term() {
  echo "[$(stamp)] stop requested - saving crawler state"
  touch data/STOP_NOW
  if [ "$child" -ne 0 ]; then wait "$child"; fi
  exit 0
}
trap on_term TERM INT

envtime() { stat -c %Y .env 2>/dev/null || echo 0; }

while true; do
  started_with=$(envtime)
  rm -f data/STOP_NOW            # a stop request left over from while no crawler was running
  python crawler/crawl.py run --platforms all --no-featured &
  child=$!
  wait "$child"; code=$?
  child=0
  if [ "$code" -eq 3 ] || [ "$code" -eq 2 ]; then
    if [ "$(envtime)" != "$started_with" ]; then
      echo "[$(stamp)] key rejected, but .env changed meanwhile - retrying in 60 s"
      sleep 60 & wait $!
      continue
    fi
    echo "[$(stamp)] API key missing/expired - waiting for a new key (deploy/set-key.sh RGAPI-...)"
    for _ in $(seq 1 30); do
      [ "$(envtime)" != "$started_with" ] && break
      sleep 30 & wait $!
    done
    echo "[$(stamp)] retrying crawl"
  else
    echo "[$(stamp)] crawler exited with code $code - restarting in 30 s"
    sleep 30 & wait $!
  fi
done
