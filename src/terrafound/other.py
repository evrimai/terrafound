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
            if type_.startswith("temporalcloud_"):
                return Lookup(self._temporalcloud(type_, v))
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
    def _vc(self, path: str, team_id: str | None = None) -> object:
        token = self._provider_value("vercel", "api_token", ["VERCEL_API_TOKEN", "VERCEL_TOKEN"])
        if not token:
            return None
        team = team_id or self._provider_value("vercel", "team", ["VERCEL_TEAM_ID", "VERCEL_TEAM"])
        sep = "&" if "?" in path else "?"
        url = "https://api.vercel.com" + path + (f"{sep}teamId={urllib.parse.quote(team)}" if team else "")
        ck = f"vc:{url}"
        if ck not in self._cache:
            self._cache[ck] = _get(url, {"Authorization": f"Bearer {token}"})
        return self._cache[ck]

    def _vercel(self, type_: str, v: V) -> list[str]:
        team = v["team_id"]
        pre = f"{team}/" if team else ""
        if type_ == "vercel_project" and v["name"]:
            p = self._vc(f"/v9/projects/{urllib.parse.quote(v['name'])}", team_id=team)
            return [pre + p["id"]] if isinstance(p, dict) and p.get("id") else []
        if type_ == "vercel_project_domain" and v["project_id"] and v["domain"]:
            return [f"{pre}{v['project_id']}/{v['domain']}"]
        if type_ == "vercel_project_environment_variable" and v["project_id"] and v["key"]:
            res = self._vc(f"/v9/projects/{v['project_id']}/env", team_id=team) or {}
            targets = set(v["target"] or [])
            hits = [
                e["id"] for e in res.get("envs", [])
                if e.get("key") == v["key"] and (not targets or set(e.get("target") or []) == targets)
                and (e.get("gitBranch") or None) == (v["git_branch"] or None)
            ]
            return [f"{pre}{v['project_id']}/{h}" for h in hits]
        return []

    # Temporal Cloud
    def _tc_list(self, path: str, keys: tuple[str, ...], params: dict[str, str] | None = None) -> list[dict]:
        token = self._provider_value("temporalcloud", "api_key", ["TEMPORAL_CLOUD_API_KEY"])
        if not token:
            return []
        endpoint = self._provider_value("temporalcloud", "endpoint", ["TEMPORAL_CLOUD_ENDPOINT"]) or "https://saas-api.tmprl.cloud"
        if not endpoint.startswith(("http://", "https://")):
            endpoint = "https://" + endpoint.split(":", 1)[0]
        headers = {"Authorization": f"Bearer {token}"}
        api_ver = os.environ.get("TEMPORAL_CLOUD_API_VERSION")
        if api_ver:
            headers["temporal-cloud-api-version"] = api_ver
        base_params = dict(params or {})
        ck = f"tc:{endpoint}:{path}:{sorted(base_params.items())}"
        if ck in self._cache:
            return self._cache[ck]  # type: ignore[return-value]
        items: list[dict] = []
        page_token = ""
        while True:
            q = dict(base_params)
            if page_token:
                q["page_token"] = page_token
            qs = ("?" + urllib.parse.urlencode(q)) if q else ""
            res = _get(endpoint.rstrip("/") + path + qs, headers) or {}
            if not isinstance(res, dict):
                break
            for k in keys:
                if isinstance(res.get(k), list):
                    items.extend(res[k])
                    break
            page_token = res.get("nextPageToken") or res.get("next_page_token") or ""
            if not page_token:
                break
        self._cache[ck] = items
        return items

    def _temporalcloud(self, type_: str, v: V) -> list[str]:
        if type_ == "temporalcloud_namespace" and v["name"]:
            want = v["name"]
            items = self._tc_list("/cloud/namespaces", ("namespaces",))
            out = []
            for ns in items:
                spec = ns.get("spec") or {}
                ns_id = ns.get("namespace") or ""
                if spec.get("name") == want or (ns_id and ns_id.split(".", 1)[0] == want):
                    if ns_id:
                        out.append(ns_id)
            return out
        if type_ == "temporalcloud_service_account" and v["name"]:
            want = v["name"]
            items = self._tc_list("/cloud/service-accounts", ("serviceAccount", "service_account", "serviceAccounts"))
            return [
                sa["id"] for sa in items
                if (sa.get("spec") or {}).get("name") == want and sa.get("id")
            ]
        if type_ == "temporalcloud_apikey" and v["display_name"] and v["owner_id"]:
            want_name, want_owner = v["display_name"], v["owner_id"]
            params = {"owner_id": str(want_owner)}
            otype = v["owner_type"]
            if otype:
                mapped = {
                    "service-account": "OWNER_TYPE_SERVICE_ACCOUNT",
                    "user": "OWNER_TYPE_USER",
                }.get(str(otype).lower(), str(otype))
                params["owner_type"] = mapped
            items = self._tc_list("/cloud/api-keys", ("apiKeys", "api_keys"), params=params)
            out = []
            for ak in items:
                spec = ak.get("spec") or {}
                dname = spec.get("displayName") or spec.get("display_name")
                oid = spec.get("ownerId") or spec.get("owner_id")
                if dname == want_name and oid == want_owner and ak.get("id"):
                    out.append(ak["id"])
            return out
        return []
