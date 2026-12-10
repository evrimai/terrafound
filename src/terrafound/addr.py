"""Parse Terraform resource instance addresses.

`module.net["a.b"].module.x[0].aws_subnet.private["us-west-2a"]` splits into module steps
and a resource step, each with an optional instance key.
"""

from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    name: str
    key: object = None  # None, int or str

    def render(self) -> str:
        if self.key is None:
            return self.name
        if isinstance(self.key, int):
            return f"{self.name}[{self.key}]"
        return f"{self.name}[{json.dumps(self.key)}]"


@dataclass(frozen=True)
class Address:
    modules: tuple[Step, ...]
    mode: str  # "managed" or "data"
    type: str
    name: str
    key: object = None

    @property
    def module_path(self) -> str:
        return ".".join(f"module.{m.render()}" for m in self.modules)

    @property
    def config_key(self) -> str:
        """Address with all instance keys removed, e.g. module.net.aws_subnet.private."""
        parts = [f"module.{m.name}" for m in self.modules]
        parts.append(("data." if self.mode == "data" else "") + f"{self.type}.{self.name}")
        return ".".join(parts)

    @property
    def module_config_key(self) -> str:
        return ".".join(f"module.{m.name}" for m in self.modules)

    def sibling(self, type_: str, name: str, key: object = None) -> "Address":
        return Address(self.modules, "managed", type_, name, key)

    def __str__(self) -> str:
        parts = [f"module.{m.render()}" for m in self.modules]
        res = Step(f"{self.type}.{self.name}", self.key).render()
        parts.append(("data." if self.mode == "data" else "") + res)
        return ".".join(parts)


def _read_key(s: str, i: int) -> tuple[object, int]:
    assert s[i] == "["
    i += 1
    if s[i] == '"':
        j = i + 1
        while True:
            if s[j] == "\\":
                j += 2
                continue
            if s[j] == '"':
                break
            j += 1
        key = json.loads(s[i : j + 1])
        assert s[j + 1] == "]", s
        return key, j + 2
    j = s.index("]", i)
    return int(s[i:j]), j + 1


def _read_ident(s: str, i: int) -> tuple[str, int]:
    j = i
    while j < len(s) and (s[j].isalnum() or s[j] in "_-"):
        j += 1
    if j == i:
        raise ValueError(f"bad address {s!r} at {i}")
    return s[i:j], j


def parse(s: str) -> Address:
    i = 0
    modules: list[Step] = []
    mode = "managed"
    while True:
        ident, i = _read_ident(s, i)
        if ident == "module":
            assert s[i] == "."
            name, i = _read_ident(s, i + 1)
            key = None
            if i < len(s) and s[i] == "[":
                key, i = _read_key(s, i)
            modules.append(Step(name, key))
            assert s[i] == ".", s
            i += 1
            continue
        if ident == "data":
            mode = "data"
            assert s[i] == "."
            ident, i = _read_ident(s, i + 1)
        type_ = ident
        assert s[i] == ".", s
        name, i = _read_ident(s, i + 1)
        key = None
        if i < len(s) and s[i] == "[":
            key, i = _read_key(s, i)
        if i != len(s):
            raise ValueError(f"trailing characters in address {s!r}")
        return Address(tuple(modules), mode, type_, name, key)


def try_parse(s: str) -> Address | None:
    try:
        return parse(s)
    except (ValueError, AssertionError, IndexError):
        return None
