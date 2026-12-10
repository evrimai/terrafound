#!/usr/bin/env bash
# End-to-end: apply a real config against moto, throw the state away, rebuild it with terrafound,
# and require that the rebuilt state matches the original and plans clean.
#   tests/e2e/run.sh [terraform|tofu]
set -euo pipefail

TF=${1:-terraform}
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
PY=${PY:-$REPO/.venv/bin/python}
WORK=${WORK:-$(mktemp -d)}; mkdir -p "$WORK"; rm -rf "$WORK/orig" "$WORK/lost" "$WORK/out"
PORT=${MOTO_PORT:-5555}

# Terraform exports OpenTelemetry traces when this is set and waits on an unreachable collector.
unset OTEL_TRACES_EXPORTER
export CHECKPOINT_DISABLE=1
export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1
export AWS_ENDPOINT_URL="http://localhost:$PORT"

"$PY" -m moto.server -p "$PORT" >"$WORK/moto.log" 2>&1 &
MOTO=$!
trap 'kill $MOTO 2>/dev/null || true' EXIT
for _ in $(seq 50); do curl -fs "$AWS_ENDPOINT_URL/moto-api/" >/dev/null 2>&1 && break; sleep 0.2; done

cp -r "$HERE/fixture" "$WORK/orig"
cp -r "$HERE/fixture" "$WORK/lost"
export TF_PLUGIN_CACHE_DIR="$WORK/plugins"
mkdir -p "$TF_PLUGIN_CACHE_DIR"

echo "== apply original ($TF)"
(cd "$WORK/orig" && $TF init -input=false -no-color >/dev/null && $TF apply -auto-approve -input=false -no-color -var "endpoint=$AWS_ENDPOINT_URL" >"$WORK/apply.log")
grep -E "^Apply complete" "$WORK/apply.log"

IDS_ARGS=""
if [ -n "${E2E_IDS_FOR:-}" ]; then
  # Hand terrafound the IDs a user would confirm by hand, for resources whose lookups need confirmation.
  "$PY" -m terrafound harvest "$WORK/orig/terraform.tfstate" | "$PY" -c '
import json, sys
want = sys.argv[1].split(",")
for a, h in json.load(sys.stdin).items():
    if any(a == w or a.startswith(w + "[") for w in want):
        print(a, h["id"])' "$E2E_IDS_FOR" > "$WORK/ids.txt"
  IDS_ARGS="--ids $WORK/ids.txt"
fi

echo "== rebuild with terrafound"
set +e
"$PY" -m terrafound rebuild "$WORK/lost" --tf "$TF" --out "$WORK/out" --no-other-lookups --var "endpoint=$AWS_ENDPOINT_URL" $IDS_ARGS ${TERRAFOUND_ARGS:-}
code=$?
set -e
echo "terrafound exit $code"
cat "$WORK/out/report.md"

"$PY" - "$WORK/orig/terraform.tfstate" "$WORK/out/terraform.tfstate" "$WORK/out/report.json" <<'EOF'
import json, sys
from terrafound.rules import STATE_ID_NOT_IMPORTABLE, Ctx, rule_id
def ids(p):
    st = json.load(open(p))
    out = {}
    for r in st["resources"]:
        if r["mode"] != "managed":
            continue
        pre = r["module"] + "." if r.get("module") else ""
        for i in r["instances"]:
            k = i.get("index_key")
            key = "" if k is None else (f"[{k}]" if isinstance(k, int) else f'["{k}"]')
            a = i["attributes"]
            # Some types store a random synthetic `id` that no import can reproduce; compare
            # the import ID instead, which names the same remote object.
            synthetic = r["type"] in STATE_ID_NOT_IMPORTABLE and not r["type"].startswith("random_")
            rid = rule_id(r["type"], a, None, Ctx(account_id=None)) if synthetic else None
            out[f"{pre}{r['type']}.{r['name']}{key}"] = rid or a.get("result") or a.get("b64_url") or a.get("id")
    return out
orig, new = ids(sys.argv[1]), ids(sys.argv[2])
rep = json.load(open(sys.argv[3]))
bad = 0
for a in sorted(orig):
    ok = new.get(a) == orig[a]
    bad += not ok
    print(("ok  " if ok else "BAD ") + a + ("" if ok else f"  want={orig[a]!r} got={new.get(a)!r}"))
fp = rep["final_plan"]
print("final plan:", fp)
if bad or any(fp[k] for k in ("create", "update", "replace", "delete")):
    sys.exit("E2E FAILED")
print("E2E PASSED")
EOF
