"""Read-only lookups for non-AWS providers that commonly sit next to AWS in a root module."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from .aws import Lookup
from .rules import V

# Datadog application key scopes each lookup needs.
DD_SCOPES = {"datadog_monitor": "monitors_read", "datadog_dashboard": "dashboards_read",
             "datadog_synthetics_test": "synthetics_read"}


def _get(url: str, headers: dict[str, str]) -> object:
    req = urllib.request.Request(url, headers={"Accept": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


class Others:
    def __init__(self, plan_variables: dict | None = None, provider_config: dict | None = None):
        self.vars = {k: (v or {}).get("value") for k, v in (plan_variables or {}).items()}
        self.pc = provider_config or {}
        self._cache: dict[str, object] = {}

    def _provider_value(self, provider: str, attr: str, env: list[str]) -> str | None:
        for e in env:
            if os.environ.get(e):
                return os.environ[e]
        for key, pc in self.pc.items():
            if pc.get("name") != provider:
                continue
            expr = (pc.get("expressions") or {}).get(attr) or {}
            if isinstance(expr.get("constant_value"), str):
                return expr["constant_value"]
            for ref in expr.get("references", []):
                if ref.startswith("var.") and isinstance(self.vars.get(ref[4:]), str):
                    return self.vars[ref[4:]]
        return None

    def lookup(self, type_: str, values: dict, unknown: dict) -> Lookup:
        v = V(values, unknown)
        provider = type_.split("_", 1)[0]
        try:
            if type_.startswith("datadog_"):
                return Lookup(self._datadog(type_, v))
            if type_.startswith("vercel_"):
                return Lookup(self._vercel(type_, v))
        except urllib.error.HTTPError as e:
            hint = ""
            if e.code == 403 and type_ in DD_SCOPES:
                hint = f" (the application key needs the {DD_SCOPES[type_]} scope)"
            return Lookup(error=f"{provider} lookup failed: {e.code} {e.reason}{hint}")
        except Exception as e:  # noqa: BLE001 - report any lookup failure instead of guessing
            return Lookup(error=f"{provider} lookup failed: {e}")
        return Lookup()

    # Datadog
    def _dd(self, path: str) -> object:
        if path in self._cache:
            return self._cache[path]
        api = self._provider_value("datadog", "api_key", ["DD_API_KEY", "DATADOG_API_KEY"])
        app = self._provider_value("datadog", "app_key", ["DD_APP_KEY", "DATADOG_APP_KEY"])
        url = self._provider_value("datadog", "api_url", ["DD_HOST", "DATADOG_HOST"]) or "https://api.datadoghq.com"
        if not api or not app:
            return None
        out = _get(url.rstrip("/") + path, {"DD-API-KEY": api, "DD-APPLICATION-KEY": app})
        self._cache[path] = out
        return out

    def _datadog(self, type_: str, v: V) -> list[str]:
        if type_ == "datadog_monitor" and v["name"]:
            res = self._dd("/api/v1/monitor?" + urllib.parse.urlencode({"name": v["name"]})) or []
            return [str(m["id"]) for m in res if m.get("name") == v["name"]]
        if type_ == "datadog_dashboard" and v["title"]:
            res = (self._dd("/api/v1/dashboard") or {}).get("dashboards", [])
            return [d["id"] for d in res if d.get("title") == v["title"]]
        if type_ == "datadog_synthetics_test" and v["name"]:
            res = (self._dd("/api/v1/synthetics/tests") or {}).get("tests", [])
            return [t["public_id"] for t in res if t.get("name") == v["name"]]
        return []

    # Vercel
    def _vc(self, path: str) -> object:
        token = self._provider_value("vercel", "api_token", ["VERCEL_API_TOKEN", "VERCEL_TOKEN"])
        if not token:
            return None
        team = self._provider_value("vercel", "team", ["VERCEL_TEAM_ID", "VERCEL_TEAM"])
        sep = "&" if "?" in path else "?"
        url = "https://api.vercel.com" + path + (f"{sep}teamId={urllib.parse.quote(team)}" if team else "")
        return _get(url, {"Authorization": f"Bearer {token}"})

    def _vercel(self, type_: str, v: V) -> list[str]:
        team = v["team_id"]
        pre = f"{team}/" if team else ""
        if type_ == "vercel_project" and v["name"]:
            p = self._vc(f"/v9/projects/{urllib.parse.quote(v['name'])}")
            return [pre + p["id"]] if isinstance(p, dict) and p.get("id") else []
        if type_ == "vercel_project_domain" and v["project_id"] and v["domain"]:
            return [f"{pre}{v['project_id']}/{v['domain']}"]
        if type_ == "vercel_project_environment_variable" and v["project_id"] and v["key"]:
            res = self._vc(f"/v9/projects/{v['project_id']}/env") or {}
            targets = set(v["target"] or [])
            hits = [
                e["id"] for e in res.get("envs", [])
                if e.get("key") == v["key"] and (not targets or set(e.get("target") or []) == targets)
                and (e.get("gitBranch") or None) == (v["git_branch"] or None)
            ]
            return [f"{pre}{v['project_id']}/{h}" for h in hits]
        return []
