"""Write resolved IDs into state without ever changing infrastructure.

Fast path: one plan with `import {}` blocks and `-target`s, applied only if every change in it
is a no-op import. Anything else (an import that would also update or replace, or a dependency
that would be created) is moved to the slow path, `terraform import`, which only writes state.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from . import addr as A
from . import log
from .plan import PlanIndex
from .tf import IMPORTS_FILE, Terraform, TerraformError

MAX_FAST_ATTEMPTS = 8


@dataclass
class CommitResult:
    imported: dict[str, str] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    via_cli: set[str] = field(default_factory=set)


def _hcl_str(s: str) -> str:
    return json.dumps(s).replace("${", "$${").replace("%{", "%%{")


def write_imports(tf: Terraform, pairs: dict[str, str]) -> dict[int, str]:
    lines = ["# Written by terrafound; removed when it exits."]
    by_line: dict[int, str] = {}
    for address, rid in sorted(pairs.items()):
        start = len(lines) + 1
        lines += ["import {", f"  to = {address}", f"  id = {_hcl_str(rid)}", "}"]
        for n in range(start, start + 4):
            by_line[n] = address
    tf.imports_path.write_text("\n".join(lines) + "\n")
    return by_line


def _blame(diags, by_line: dict[int, str], candidates: set[str]) -> dict[str, str]:
    bad: dict[str, str] = {}
    for d in diags:
        who = None
        if d.filename and d.filename.endswith(IMPORTS_FILE) and d.line in by_line:
            who = by_line[d.line]
        elif d.address:
            pa = A.try_parse(d.address)
            who = d.address if d.address in candidates else (str(pa) if pa and str(pa) in candidates else None)
        if who:
            bad[who] = f"{d.summary}: {d.detail}".strip(": ")
    return bad


def commit(tf: Terraform, pairs: dict[str, str], idx: PlanIndex, force_cli: set[str] | None = None) -> CommitResult:
    res = CommitResult()
    fast = {a: i for a, i in pairs.items() if a not in (force_cli or set())}
    cli = {a: i for a, i in pairs.items() if a in (force_cli or set())}
    planfile = tf.workdir / "commit.tfplan"

    for _ in range(MAX_FAST_ATTEMPTS):
        if not fast:
            break
        by_line = write_imports(tf, fast)
        try:
            tf.plan(planfile, targets=sorted(fast))
        except TerraformError as e:
            bad = _blame(e.diagnostics, by_line, set(fast))
            if not bad:
                log.warn("import plan failed and the error names no import; using `import` one by one\n" + str(e))
                cli.update(fast)
                fast = {}
                break
            for a, why in bad.items():
                res.failed[a] = why
                fast.pop(a, None)
            continue

        plan = tf.show(planfile)
        dirty: set[str] = set()
        offenders: set[str] = set()
        for rc in plan.get("resource_changes", []):
            if rc.get("mode") != "managed":
                continue
            ch = rc.get("change") or {}
            actions = ch.get("actions", [])
            if ch.get("importing"):
                if actions != ["no-op"]:
                    dirty.add(rc["address"])
            elif actions not in (["no-op"], ["read"]):
                offenders.add(rc["address"])
        for a in dirty & set(fast):
            cli[a] = fast.pop(a)
        if offenders:
            off_keys = {A.parse(o).config_key for o in offenders}
            moved = [a for a in fast if off_keys & idx.closure(A.parse(a).config_key)]
            if not moved:
                moved = list(fast)
            for a in moved:
                cli[a] = fast.pop(a)
        if dirty or offenders:
            continue
        tf.apply_plan(planfile)
        res.imported.update(fast)
        log.info(f"imported {len(fast)} resources (no-op imports)")
        fast = {}
        break
    cli.update(fast)

    if tf.imports_path.exists():
        tf.imports_path.unlink()
    if cli:
        log.info(f"importing {len(cli)} resources one at a time with `import` (state only)")
    in_state = tf.state_addresses()
    for a, rid in sorted(cli.items()):
        if a in in_state:
            res.imported[a] = rid
            continue
        ok, out = tf.import_cli(a, rid)
        if ok:
            res.imported[a] = rid
            res.via_cli.add(a)
        else:
            res.failed[a] = _short_error(out)
    return res


def _short_error(out: str) -> str:
    lines = [ln.strip() for ln in out.splitlines() if ln.strip() and not ln.startswith(("│ ", "╷", "╵"))]
    err = [ln for ln in out.splitlines() if "Error:" in ln]
    text = (err[0].split("Error:", 1)[1].strip() if err else (lines[-1] if lines else out)).strip()
    return text[:300]
