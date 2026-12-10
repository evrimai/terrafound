"""Final verification plan and the human/agent-readable report."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .resolve import Resolution


def _changed_paths(ch: dict) -> list[str]:
    before, after, unknown = ch.get("before") or {}, ch.get("after") or {}, ch.get("after_unknown") or {}
    keys = set(before) | set(after) | {k for k, v in unknown.items() if v}
    return sorted(k for k in keys if k != "tags_all" and (before.get(k) != after.get(k) or unknown.get(k) is True))


def summarize(plan: dict) -> dict:
    out: dict[str, list] = {"create": [], "update": [], "replace": [], "delete": [], "import": []}
    for rc in plan.get("resource_changes", []):
        if rc.get("mode") != "managed":
            continue
        ch = rc.get("change") or {}
        a = ch.get("actions", [])
        entry = {"address": rc["address"], "type": rc["type"]}
        if ch.get("importing"):
            out["import"].append(entry | {"id": ch["importing"].get("id")})
        if a == ["create"]:
            out["create"].append(entry)
        elif a == ["update"]:
            out["update"].append(entry | {"changes": _changed_paths(ch)})
        elif sorted(a) == ["create", "delete"]:
            out["replace"].append(entry | {"because": ch.get("replace_paths") or rc.get("action_reason")})
        elif a == ["delete"]:
            out["delete"].append(entry)
    return out


def write(out_dir: Path, summary: dict, resolutions: dict[str, Resolution], local: dict, imported: dict[str, str],
          sources: dict[str, str], tf_bin: str, variables: dict | None = None) -> Path:
    by_addr = resolutions
    report = {
        "state": str(out_dir / "terraform.tfstate"),
        "imported": len(imported),
        "imported_by_source": dict(Counter(sources.get(a, "?").split(":")[0] for a in imported)),
        "final_plan": {k: len(v) for k, v in summary.items()},
        "create": [e | {"resolution": by_addr[e["address"]].to_json() if e["address"] in by_addr else None} for e in summary["create"]],
        "update": summary["update"],
        "replace": summary["replace"],
        "delete": summary["delete"],
        "variables": variables or {},
        "local_values": {a: {"recovered": bool(v[0]), "note": v[1]} for a, v in local.items()},
    }
    (out_dir / "report.json").write_text(json.dumps(report, indent=2))

    fp = report["final_plan"]
    lines = [
        "# terrafound report",
        "",
        f"State written to `{report['state']}`.",
        "",
        f"- **Imported:** {len(imported)} resources ({', '.join(f'{k}: {v}' for k, v in sorted(report['imported_by_source'].items()))})",
        f"- **Final plan:** {fp['create']} to create, {fp['update']} to update, {fp['replace']} to replace, {fp['delete']} to destroy",
        "",
    ]
    if fp["replace"] or fp["delete"]:
        lines += ["> **Do not apply.** The plan replaces or destroys real resources. Fix the items below first.", ""]
    if summary["replace"]:
        lines += ["## Would be replaced", ""]
        for e in summary["replace"]:
            lines.append(f"- `{e['address']}` because of `{e['because']}`")
        lines.append("")
    if summary["create"]:
        lines += ["## Not imported (plan would create these)", "", "| Address | Status | Detail |", "|---|---|---|"]
        for e in report["create"]:
            r = e["resolution"] or {}
            detail = r.get("note", "")
            if r.get("candidates"):
                detail += " Candidates: " + ", ".join(f"`{c}`" for c in r["candidates"][:5])
            lines.append(f"| `{e['address']}` | {r.get('status', 'unresolved')} | {detail} |")
        lines.append("")
    if summary["update"]:
        lines += ["## Imported, but the plan updates them in place", "",
                  "Usually write-only arguments AWS can't read back (passwords, `force_destroy`) or real drift. Review each.", ""]
        for e in summary["update"]:
            lines.append(f"- `{e['address']}`: {', '.join(f'`{c}`' for c in e['changes'][:8])}")
        lines.append("")
    if local:
        lines += ["## Local-only values (random_*, tls_*)", ""]
        for a, (rid, note) in sorted(local.items()):
            lines.append(f"- `{a}`: {'recovered' if rid else '**not recovered**'}. {note}")
        lines.append("")
    if variables:
        lines += ["## Variables with no value", "",
                  "These had no value (HCP Terraform workspace variables don't survive the workspace). Recovered values are in `recovered.tfvars.json`, which contains secrets.", ""]
        for name, v in sorted(variables.items()):
            if v.get("recovered"):
                lines.append(f"- `{name}`: recovered from {', '.join(f'`{w}`' for w in v['from'][:3])}")
            else:
                lines.append(f"- `{name}`: **not recovered**. {v.get('note', '')}. Pass it with `--var` or `--var-file`.")
        lines.append("")
    lines += [
        "## Next steps",
        "",
        "1. Fix anything above with `--ids ids.txt` (lines of `address id`) and run `terrafound rebuild` again; it picks up where it left off.",
        "2. Upload the state: `terrafound push <state> s3://bucket/key`.",
        f"3. Replace the `cloud {{}}` block with `backend \"s3\" {{ bucket = ..., key = ..., region = ..., use_lockfile = true }}`, run `{tf_bin} init -reconfigure`, then `{tf_bin} plan` and confirm it matches this report before any apply.",
    ]
    md = out_dir / "report.md"
    md.write_text("\n".join(lines) + "\n")
    return md
