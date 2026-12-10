"""Write resolved IDs into state without ever changing infrastructure.

One plan with `import {}` blocks and `-target`s reads every object. The saved plan's prior state
holds those objects exactly as `apply` would write them, so we copy them into our state file
and never apply. If the plan file can't be read, or with `--import-only`, each address goes
through `terraform import` instead, which also only writes state.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from . import addr as A
from . import log
from .rules import SECRET_ID_TYPES
from .tf import IMPORTS_FILE, Terraform, TerraformError

MAX_PLAN_ATTEMPTS = 8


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


def commit(tf: Terraform, pairs: dict[str, str], in_config: set[str] | None = None) -> CommitResult:
    """Import `pairs` (address -> ID) into state. `in_config` are addresses the configuration
    already imports with its own `import {}` blocks; they are targeted but not written again."""
    res = CommitResult()
    in_config = in_config or set()
    in_state = tf.state_addresses()
    for a in [a for a in pairs if a in in_state]:
        res.imported[a] = pairs[a]
    todo = {a: i for a, i in pairs.items() if a not in in_state}
    cli: dict[str, str] = {}
    if tf.import_only:
        # Secret values would be on the `terraform import` command line, so they use the plan path.
        cli = {a: i for a, i in todo.items() if A.parse(a).type not in SECRET_ID_TYPES}
        todo = {a: i for a, i in todo.items() if a not in cli}
    planfile = tf.workdir / "commit.tfplan"

    for _ in range(MAX_PLAN_ATTEMPTS):
        if not todo:
            break
        by_line = write_imports(tf, {a: i for a, i in todo.items() if a not in in_config})
        try:
            tf.plan(planfile, targets=sorted(todo))
        except TerraformError as e:
            bad = _blame(e.diagnostics, by_line, set(todo))
            if not bad:
                log.warn("import plan failed and the error names no import; using `import` one by one\n" + str(e))
                cli.update({a: i for a, i in todo.items() if a not in in_config})
                todo = {}
                break
            for a, why in bad.items():
                res.failed[a] = why
                todo.pop(a, None)
            continue
        src = tf.plan_state(planfile)
        if src is None:
            log.warn("can't read the state stored in the plan file; using `import` one by one")
            cli.update({a: i for a, i in todo.items() if a not in in_config})
            todo = {}
            break
        written = tf.merge_instances(src, set(todo))
        for a, rid in todo.items():
            if a in written:
                res.imported[a] = rid
            else:
                res.failed[a] = "the import plan did not read this object"
        log.info(f"imported {len(written)} resources from one plan")
        todo = {}
        break
    for a, rid in todo.items():
        res.failed[a] = "import plan kept failing"

    if tf.imports_path.exists():
        tf.imports_path.unlink()
    if cli:
        log.info(f"importing {len(cli)} resources one at a time with `import` (state only)")
    # `import` evaluates the whole configuration, so a `for_each` over a resource that isn't in
    # state yet fails every import until that resource is in. Retry while a pass makes progress.
    while cli:
        failed: dict[str, str] = {}
        for a, rid in sorted(cli.items()):
            ok, out = tf.import_cli(a, rid)
            if ok:
                res.imported[a] = rid
                res.via_cli.add(a)
            else:
                failed[a] = _short_error(out)
        if len(failed) == len(cli):
            res.failed.update(failed)
            break
        cli = {a: cli[a] for a in failed}
    return res


_CONFIG_ERRORS = ("Invalid for_each argument", "Invalid count argument", "Invalid index")
_AT = re.compile(r"on (\S+) line (\d+)")


def _short_error(out: str) -> str:
    lines = [ln.strip() for ln in out.splitlines() if ln.strip() and not ln.startswith(("│ ", "╷", "╵"))]
    err = [ln for ln in out.splitlines() if "Error:" in ln]
    text = (err[0].split("Error:", 1)[1].strip() if err else (lines[-1] if lines else out)).strip()
    if any(c in text for c in _CONFIG_ERRORS):
        m = _AT.search(out)
        where = f" at {m.group(1)}:{m.group(2)}" if m else ""
        return (f"{text}{where}: `terraform import` evaluates the whole configuration and can't handle this; "
                "run without --import-only, which imports through a plan")[:400]
    return text[:300]
