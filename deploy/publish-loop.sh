#!/usr/bin/env bash
# Every PUBLISH_EVERY_MIN minutes: rebuild the stats from data/crawl.sqlite and push the new
# web/public/data/mastery.json to GitHub (aggregated numbers only - no player ids ever leave the server).
# GitHub Actions then rebuilds and redeploys the site (.github/workflows/pages.yml).
cd /app || exit 1
EVERY=${PUBLISH_EVERY_MIN:-60}
MIN_SAMPLES=${PUBLISH_MIN_SAMPLES:-3000}
KEY=/app/data/secrets/deploy_key
export GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=/app/data/secrets/known_hosts"
git config --global --add safe.directory /app
git config --global user.name "mastery-curve-bot"
git config --global user.email "mastery-curve-bot@users.noreply.github.com"
stamp() { date '+%F %T'; }
trap 'exit 0' TERM INT

while true; do
  n=$(python - <<'EOF'
import sqlite3
try:
    c = sqlite3.connect("file:data/crawl.sqlite?mode=ro", uri=True, timeout=30)
    print(c.execute("SELECT COUNT(*) FROM samples").fetchone()[0])
except Exception:
    print(0)
EOF
)
  if [ "${n:-0}" -ge "$MIN_SAMPLES" ]; then
    if python analysis/build_dataset.py --db data/crawl.sqlite --out web/public/data/mastery.json > data/publish_build.log 2>&1; then
      git add web/public/data/mastery.json
      if git diff --cached --quiet; then
        echo "[$(stamp)] no change to publish ($n samples)"
      else
        git commit -q -m "data: $(printf "%'d" "$n") samples" \
          && git pull -q --rebase --autostash origin main \
          && git push -q origin HEAD:main \
          && echo "[$(stamp)] published dataset with $n samples" \
          || echo "[$(stamp)] push FAILED (will retry next round)"
      fi
    else
      echo "[$(stamp)] build FAILED - see data/publish_build.log"
    fi
  else
    echo "[$(stamp)] waiting for data: $n usable samples (< $MIN_SAMPLES)"
  fi
  sleep $((EVERY * 60)) & wait $!
done
