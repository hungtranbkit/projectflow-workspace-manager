#!/usr/bin/env bash
# Owner-operated aggregate snapshot publisher; never controls any agent.
set -euo pipefail
repo="hungtranbkit/projectflow-workspace-manager"
out_dir="$HOME/.local/state/projectflow-live-view"
src="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$out_dir"
chmod 700 "$out_dir"

# Stage the candidate on the same filesystem. Neither a failed validation
# nor a failed GitHub write may advance the previous local archive.
candidate="$(mktemp "$out_dir/.live-status-candidate-XXXXXX")"
trap 'rm -f -- "$candidate"' EXIT

# Fail closed: no fresh archive commit when LIVE is stale, incomplete or unavailable.
curl --fail --silent --show-error --proto "=http" --noproxy "*" --connect-timeout 5 --max-time 25 --max-filesize 1048576 \
  "http://127.0.0.1:18772/projectflow-live/snapshot" | \
  python3 "$src/archive_live_snapshot.py" --output "$candidate"

# Only the validated aggregate projection is sent; no per-session details.
sha="$(gh api "repos/$repo/contents/live-status.json?ref=live-data" --jq '.sha')"
[[ "$sha" =~ ^[0-9a-f]{40}$ ]]
payload="$(base64 -w0 "$candidate")"
gh api --method PUT "repos/$repo/contents/live-status.json" \
  -f branch=live-data \
  -f message="data(view): refresh public aggregate without rebuilding Pages" \
  -f sha="$sha" \
  -f content="$payload" \
  --jq '"PUBLISHED_COMMIT="+.commit.sha'
unset payload
# GitHub accepted the versioned update. Commit the local candidate last.
mv -f -- "$candidate" "$out_dir/live-status.json"
