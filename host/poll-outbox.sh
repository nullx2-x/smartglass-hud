#!/bin/bash
# Poll the host PC via SSH. Remote output is untrusted transcript data.
set -euo pipefail
umask 077
export LC_ALL=C
SEEN=${SGH_SEEN_FILE:-"$(dirname "$0")/.outbox-seen"}
SSH=${SGH_SSH:-ssh}
HOST=${SGH_SSH_HOST:?Set SGH_SSH_HOST to the host PC SSH destination}
touch "$SEEN"

# The script is constant. Only JSON data crosses stdin, including any path
# override. Otherwise use the host PC's environment and home directory.
command64=$(python3 -c 'import base64,sys; print(base64.b64encode(sys.stdin.read().encode("utf-16le")).decode())' <<'PS'
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$request = [Console]::ReadLine() | ConvertFrom-Json
$dir = $request.dir
if (!$dir) { $dir = $env:SGH_OUTBOX_DIR }
if (!$dir) { $dir = Join-Path $HOME 'voice-outbox' }
if (!$request.name) {
  Get-ChildItem -LiteralPath $dir -File | Select-Object -ExpandProperty Name
} else {
  if ($request.name -cnotmatch '\A[0-9]{8}-[0-9]{6}\.json\z') { exit 1 }
  $file = Get-Item -LiteralPath (Join-Path $dir $request.name)
  if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { exit 1 }
  Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8
}
PS
)
remote_outbox() {
  python3 -c 'import json,sys; print(json.dumps(dict(dir=sys.argv[1], name=sys.argv[2])))' \
    "${SGH_OUTBOX_DIR:-}" "$1" |
    "$SSH" -T -- "$HOST" "powershell.exe -NoProfile -NonInteractive -EncodedCommand $command64"
}
for ((i=0; i<250; i++)); do
  if names=$(remote_outbox ""); then
    while IFS= read -r n; do
      n=${n%$'\r'}
      [[ $n =~ ^[0-9]{8}-[0-9]{6}\.json$ ]] || continue
      if grep -Fxq -- "$n" "$SEEN"; then continue; else [[ $? == 1 ]] || exit 1; fi
      content=$(remote_outbox "$n") || continue
      printf '%s' "$content" | python3 -c '
import json, sys
obj = json.load(sys.stdin)
if not isinstance(obj, dict) or not isinstance(obj.get("text"), str) or not obj["text"].strip():
    sys.exit(1)
' 2>/dev/null || continue
      printf 'NEW_TRANSCRIPT %s\n%s\n' "$n" "$content"
      printf '%s\n' "$n" >> "$SEEN"
      exit 0
    done <<< "$names"
  fi
  sleep 12
done
echo "POLL_TIMEOUT"
