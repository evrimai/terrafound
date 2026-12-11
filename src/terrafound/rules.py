"""Import IDs derivable from a resource's own known attribute values.

Each rule takes a `V` (attribute view) and a `Ctx` and returns the import ID, or None when
the attributes it needs are not known yet. Rules work on planned config values (`after`) and
on full attribute sets from an old state file alike.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass
from typing import Callable


@dataclass
class Ctx:
    account_id: str | None
    partition: str = "aws"
    region: str | None = None


class V:
    def __init__(self, values: dict, unknown: dict | None = None):
        self.values = values or {}
        self.unknown = unknown or {}

    def __getitem__(self, k: str) -> object:
        if self.unknown.get(k) is True:
            return None
        v = self.values.get(k)
        if v in ("", [], {}):
            return None
        return v

    def get(self, k: str, default: object = None) -> object:
        v = self[k]
        return default if v is None else v


Rule = Callable[[V, Ctx], "str | None"]


def attr(name: str) -> Rule:
    return lambda v, c: _s(v[name])


def fmt(template: str) -> Rule:
    fields = [f for _, f, _, _ in string.Formatter().parse(template) if f]

    def rule(v: V, c: Ctx) -> str | None:
        vals = {}
        for f in fields:
            if f in ("account_id", "partition", "region"):
                x = getattr(c, f) if v[f] is None else v[f]
            else:
                x = v[f]
            if x is None:
                return None
            vals[f] = x
        return template.format(**vals)

    return rule


def _s(x: object) -> str | None:
    return x if isinstance(x, str) and x else None


def first(*rules: Rule) -> Rule:
    def rule(v: V, c: Ctx) -> str | None:
        for r in rules:
            x = r(v, c)
            if x:
                return x
        return None

    return rule


def iam_policy_arn(v: V, c: Ctx) -> str | None:
    if v["arn"]:
        return v["arn"]
    name, path = v["name"], v.get("path", "/")
    if not name or not c.account_id:
        return None
    return f"arn:{c.partition}:iam::{c.account_id}:policy{path}{name}"


def oidc_provider_arn(v: V, c: Ctx) -> str | None:
    if v["arn"]:
        return v["arn"]
    url = v["url"]
    if not url or not c.account_id:
        return None
    host = url.removeprefix("https://")
    return f"arn:{c.partition}:iam::{c.account_id}:oidc-provider/{host}"


def sns_topic_arn(v: V, c: Ctx) -> str | None:
    if v["arn"]:
        return v["arn"]
    name = v["name"]
    if not name or not c.account_id or not c.region:
        return None
    return f"arn:{c.partition}:sns:{c.region}:{c.account_id}:{name}"


def event_rule_id(v: V, c: Ctx) -> str | None:
    name = v["name"]
    if not name:
        return None
    bus = v["event_bus_name"]
    return name if not bus or bus == "default" else f"{bus}/{name}"


def event_target_id(v: V, c: Ctx) -> str | None:
    rule, tid = v["rule"], v["target_id"]
    if not rule or not tid:
        return None
    bus = v["event_bus_name"] or "default"
    return f"{bus}/{rule}/{tid}"


def s3_bucket_sub(v: V, c: Ctx) -> str | None:
    b = v["bucket"]
    if not b:
        return None
    owner = v["expected_bucket_owner"]
    return f"{b},{owner}" if owner else b


def s3_bucket_acl(v: V, c: Ctx) -> str | None:
    b = v["bucket"]
    if not b:
        return None
    parts = [b]
    if v["expected_bucket_owner"]:
        parts.append(v["expected_bucket_owner"])
    if v["acl"]:
        parts.append(v["acl"])
    return ",".join(parts)


def route53_record(v: V, c: Ctx) -> str | None:
    zone, name, typ = v["zone_id"], v["name"], v["type"]
    if not zone or not name or not typ:
        return None
    rid = f"{zone}_{name}_{typ}"
    if v["set_identifier"]:
        rid += f"_{v['set_identifier']}"
    return rid


def sg_rule(v: V, c: Ctx) -> str | None:
    sg, typ, proto = v["security_group_id"], v["type"], v["protocol"]
    frm, to = v.values.get("from_port"), v.values.get("to_port")
    if not sg or not typ or proto is None or frm is None or to is None:
        return None
    sources = []
    for k in ("cidr_blocks", "ipv6_cidr_blocks", "prefix_list_ids"):
        sources += list(v.values.get(k) or [])
    if v["source_security_group_id"]:
        sources.append(v["source_security_group_id"])
    if v.values.get("self"):
        sources.append("self")
    if not sources:
        return None
    return f"{sg}_{typ}_{proto}_{frm}_{to}_" + "_".join(sources)


def route_id(v: V, c: Ctx) -> str | None:
    rt = v["route_table_id"]
    dest = v["destination_cidr_block"] or v["destination_ipv6_cidr_block"] or v["destination_prefix_list_id"]
    return f"{rt}_{dest}" if rt and dest else None


def rta_id(v: V, c: Ctx) -> str | None:
    rt = v["route_table_id"]
    target = v["subnet_id"] or v["gateway_id"]
    return f"{target}/{rt}" if rt and target else None


def lambda_permission(v: V, c: Ctx) -> str | None:
    fn, sid = v["function_name"], v["statement_id"]
    if not fn or not sid:
        return None
    q = v["qualifier"]
    return f"{fn}:{q}/{sid}" if q else f"{fn}/{sid}"


def secret_version(v: V, c: Ctx) -> str | None:
    sid, ver = v["secret_id"], v["version_id"]
    return f"{sid}|{ver}" if sid and ver else None


def budgets(v: V, c: Ctx) -> str | None:
    name = v["name"]
    acct = v["account_id"] or c.account_id
    return f"{acct}:{name}" if name and acct else None


def network_acl_rule_id(v: V, c: Ctx) -> str | None:
    nacl = v["network_acl_id"]
    num = v.values.get("rule_number")
    proto = v["protocol"]
    if not nacl or num is None or proto is None or v.unknown.get("rule_number") is True or v.unknown.get("egress") is True:
        return None
    egress = "true" if v.values.get("egress") else "false"
    return f"{nacl}:{num}:{proto}:{egress}"


def _k8s_meta(namespaced: bool) -> Rule:
    def rule(v: V, c: Ctx) -> str | None:
        meta = v.values.get("metadata")
        if v.unknown.get("metadata") is True or not isinstance(meta, list) or not meta or not isinstance(meta[0], dict):
            return None
        unk = v.unknown.get("metadata")
        unk0 = unk[0] if isinstance(unk, list) and unk and isinstance(unk[0], dict) else {}
        if unk0.get("name") is True:
            return None
        name = _s(meta[0].get("name"))
        if not name:
            return None
        if not namespaced:
            return name
        if unk0.get("namespace") is True:
            return None
        ns = _s(meta[0].get("namespace")) or "default"
        return f"{ns}/{name}"

    return rule


def helm_release_id(v: V, c: Ctx) -> str | None:
    name = _s(v["name"])
    if not name or v.unknown.get("namespace") is True:
        return None
    ns = _s(v["namespace"]) or "default"
    return f"{ns}/{name}"


_YAML_SCALAR = re.compile(r'^[ \t]*([A-Za-z0-9_-]+)[ \t]*:[ \t]*(.+?)[ \t]*$')


def _unquote_yaml(raw: str) -> str | None:
    s = raw.strip()
    if not s or s.startswith("#"):
        return None
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    if " #" in s:
        s = s.split(" #", 1)[0].rstrip()
    return s or None


def kubectl_manifest_id(v: V, c: Ctx) -> str | None:
    body = _s(v["yaml_body"])
    if not body:
        return None
    api_version: str | None = None
    kind: str | None = None
    name: str | None = None
    namespace: str | None = None
    in_meta = False
    meta_indent = -1
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped == "---":
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            in_meta = False
            if stripped == "metadata:":
                in_meta = True
                meta_indent = 0
                continue
            m = _YAML_SCALAR.match(line)
            if m:
                k, val = m.group(1), _unquote_yaml(m.group(2))
                if k == "apiVersion" and val:
                    api_version = val
                elif k == "kind" and val:
                    kind = val
        elif in_meta:
            if meta_indent == 0:
                meta_indent = indent
            if indent == meta_indent:
                m = _YAML_SCALAR.match(line)
                if m:
                    k, val = m.group(1), _unquote_yaml(m.group(2))
                    if k == "name" and val:
                        name = val
                    elif k == "namespace" and val:
                        namespace = val
    if not api_version or not kind or not name:
        return None
    return f"{api_version}//{kind}//{name}//{namespace}" if namespace else f"{api_version}//{kind}//{name}"


RULES: dict[str, Rule] = {
    # IAM
    "aws_iam_role": attr("name"),
    "aws_iam_user": attr("name"),
    "aws_iam_group": attr("name"),
    "aws_iam_instance_profile": attr("name"),
    "aws_iam_policy": iam_policy_arn,
    "aws_iam_role_policy": fmt("{role}:{name}"),
    "aws_iam_user_policy": fmt("{user}:{name}"),
    "aws_iam_group_policy": fmt("{group}:{name}"),
    "aws_iam_role_policy_attachment": fmt("{role}/{policy_arn}"),
    "aws_iam_user_policy_attachment": fmt("{user}/{policy_arn}"),
    "aws_iam_group_policy_attachment": fmt("{group}/{policy_arn}"),
    "aws_iam_openid_connect_provider": oidc_provider_arn,
    "aws_iam_service_linked_role": attr("arn"),
    "aws_iam_user_group_membership": None,  # type: ignore[dict-item]
    "aws_iam_account_alias": attr("account_alias"),
    "aws_iam_account_password_policy": lambda v, c: "iam-account-password-policy",
    # S3
    "aws_s3_bucket": attr("bucket"),
    "aws_s3_bucket_policy": attr("bucket"),
    "aws_s3_bucket_versioning": s3_bucket_sub,
    "aws_s3_bucket_server_side_encryption_configuration": s3_bucket_sub,
    "aws_s3_bucket_public_access_block": attr("bucket"),
    "aws_s3_bucket_ownership_controls": attr("bucket"),
    "aws_s3_bucket_lifecycle_configuration": s3_bucket_sub,
    "aws_s3_bucket_logging": s3_bucket_sub,
    "aws_s3_bucket_cors_configuration": s3_bucket_sub,
    "aws_s3_bucket_website_configuration": s3_bucket_sub,
    "aws_s3_bucket_accelerate_configuration": s3_bucket_sub,
    "aws_s3_bucket_request_payment_configuration": s3_bucket_sub,
    "aws_s3_bucket_object_lock_configuration": s3_bucket_sub,
    "aws_s3_bucket_replication_configuration": attr("bucket"),
    "aws_s3_bucket_notification": attr("bucket"),
    "aws_s3_bucket_acl": s3_bucket_acl,
    "aws_s3_bucket_intelligent_tiering_configuration": fmt("{bucket}:{name}"),
    "aws_s3_bucket_metric": fmt("{bucket}:{name}"),
    "aws_s3_bucket_analytics_configuration": fmt("{bucket}:{name}"),
    "aws_s3_bucket_inventory": fmt("{bucket}:{name}"),
    "aws_s3_object": fmt("{bucket}/{key}"),
    "aws_s3_account_public_access_block": lambda v, c: v["account_id"] or c.account_id,
    # Messaging, logs, params, secrets
    "aws_sqs_queue": attr("url"),
    "aws_sqs_queue_policy": attr("queue_url"),
    "aws_sns_topic": sns_topic_arn,
    "aws_sns_topic_policy": lambda v, c: v["arn"],
    "aws_cloudwatch_log_group": attr("name"),
    "aws_cloudwatch_log_subscription_filter": fmt("{log_group_name}|{name}"),
    "aws_cloudwatch_log_metric_filter": fmt("{log_group_name}:{name}"),
    "aws_cloudwatch_metric_alarm": attr("alarm_name"),
    "aws_cloudwatch_composite_alarm": attr("alarm_name"),
    "aws_cloudwatch_dashboard": attr("dashboard_name"),
    "aws_cloudwatch_event_rule": event_rule_id,
    "aws_cloudwatch_event_target": event_target_id,
    "aws_cloudwatch_event_bus": attr("name"),
    "aws_ssm_parameter": attr("name"),
    "aws_secretsmanager_secret_version": secret_version,
    "aws_secretsmanager_secret_policy": attr("secret_arn"),
    "aws_kms_alias": attr("name"),
    # Compute / containers
    "aws_ecr_repository": attr("name"),
    "aws_ecr_lifecycle_policy": attr("repository"),
    "aws_ecr_repository_policy": attr("repository"),
    "aws_eks_cluster": attr("name"),
    "aws_eks_node_group": fmt("{cluster_name}:{node_group_name}"),
    "aws_eks_addon": fmt("{cluster_name}:{addon_name}"),
    "aws_eks_access_entry": fmt("{cluster_name}:{principal_arn}"),
    "aws_eks_access_policy_association": fmt("{cluster_name}#{principal_arn}#{policy_arn}"),
    "aws_eks_fargate_profile": fmt("{cluster_name}:{fargate_profile_name}"),
    "aws_ecs_cluster": attr("name"),
    "aws_lambda_function": attr("function_name"),
    "aws_lambda_permission": lambda_permission,
    "aws_lambda_alias": fmt("{function_name}/{name}"),
    "aws_launch_template": attr("id"),
    # Networking with deterministic IDs
    "aws_route53_record": route53_record,
    "aws_route": route_id,
    "aws_route_table_association": rta_id,
    "aws_security_group_rule": sg_rule,
    "aws_default_network_acl": attr("default_network_acl_id"),
    "aws_default_route_table": attr("default_route_table_id"),
    "aws_main_route_table_association": None,  # type: ignore[dict-item]
    # Databases / caches
    "aws_db_subnet_group": attr("name"),
    "aws_db_parameter_group": attr("name"),
    "aws_db_option_group": attr("name"),
    "aws_db_instance": attr("identifier"),
    "aws_rds_cluster": attr("cluster_identifier"),
    "aws_rds_cluster_instance": attr("identifier"),
    "aws_rds_cluster_parameter_group": attr("name"),
    "aws_elasticache_subnet_group": attr("name"),
    "aws_elasticache_parameter_group": attr("name"),
    "aws_elasticache_replication_group": attr("replication_group_id"),
    "aws_elasticache_cluster": attr("cluster_id"),
    "aws_elasticache_serverless_cache": attr("name"),
    "aws_dynamodb_table": attr("name"),
    # CloudFront
    "aws_cloudfront_function": attr("name"),
    # Misc
    "aws_backup_vault": attr("name"),
    "aws_accessanalyzer_analyzer": attr("analyzer_name"),
    "aws_ce_cost_allocation_tag": attr("tag_key"),
    "aws_budgets_budget": budgets,
    "aws_cloudtrail": attr("name"),
    "aws_sfn_state_machine": attr("arn"),
    "aws_api_gateway_rest_api": attr("id"),
    "aws_api_gateway_account": lambda v, c: "api-gateway-account",
    "aws_apigatewayv2_domain_name": attr("domain_name"),
    "aws_ec2_tag": fmt("{resource_id},{key}"),
    "aws_network_acl_rule": network_acl_rule_id,
    "aws_lb_listener_certificate": fmt("{listener_arn}_{certificate_arn}"),
    "aws_wafv2_web_acl_association": fmt("{web_acl_arn},{resource_arn}"),
    "aws_wafv2_web_acl_logging_configuration": attr("resource_arn"),
    "aws_codeartifact_domain": fmt("arn:{partition}:codeartifact:{region}:{account_id}:domain/{domain}"),
    "aws_codeartifact_repository": fmt("arn:{partition}:codeartifact:{region}:{account_id}:repository/{domain}/{repository}"),
    "tailscale_acl": lambda v, c: "acl",
    # Kubernetes / Helm / kubectl
    "kubernetes_namespace": _k8s_meta(False),
    "kubernetes_namespace_v1": _k8s_meta(False),
    "kubernetes_storage_class": _k8s_meta(False),
    "kubernetes_storage_class_v1": _k8s_meta(False),
    "kubernetes_cluster_role": _k8s_meta(False),
    "kubernetes_cluster_role_v1": _k8s_meta(False),
    "kubernetes_cluster_role_binding": _k8s_meta(False),
    "kubernetes_cluster_role_binding_v1": _k8s_meta(False),
    "kubernetes_secret": _k8s_meta(True),
    "kubernetes_secret_v1": _k8s_meta(True),
    "kubernetes_config_map": _k8s_meta(True),
    "kubernetes_config_map_v1": _k8s_meta(True),
    "kubernetes_service_account": _k8s_meta(True),
    "kubernetes_service_account_v1": _k8s_meta(True),
    "kubernetes_service": _k8s_meta(True),
    "kubernetes_service_v1": _k8s_meta(True),
    "kubernetes_deployment": _k8s_meta(True),
    "kubernetes_deployment_v1": _k8s_meta(True),
    "kubernetes_daemon_set_v1": _k8s_meta(True),
    "kubernetes_stateful_set_v1": _k8s_meta(True),
    "kubernetes_job_v1": _k8s_meta(True),
    "kubernetes_cron_job_v1": _k8s_meta(True),
    "kubernetes_ingress_v1": _k8s_meta(True),
    "kubernetes_role": _k8s_meta(True),
    "kubernetes_role_v1": _k8s_meta(True),
    "kubernetes_role_binding": _k8s_meta(True),
    "kubernetes_role_binding_v1": _k8s_meta(True),
    "kubernetes_pod_disruption_budget_v1": _k8s_meta(True),
    "kubernetes_horizontal_pod_autoscaler_v2": _k8s_meta(True),
    "kubernetes_network_policy_v1": _k8s_meta(True),
    "kubernetes_persistent_volume_claim": _k8s_meta(True),
    "kubernetes_persistent_volume_claim_v1": _k8s_meta(True),
    "helm_release": helm_release_id,
    "kubectl_manifest": kubectl_manifest_id,
    # Datadog: the import ID for these is the metric name
    "datadog_logs_metric": attr("name"),
    "datadog_spans_metric": attr("name"),
    "datadog_metric_metadata": attr("metric"),
}
RULES = {k: v for k, v in RULES.items() if v is not None}

# Types whose state `id` (what `Refreshing state... [id=...]` prints) is NOT a valid import ID.
# For these, log-harvested IDs are ignored and the rule above is used instead.
STATE_ID_NOT_IMPORTABLE = {
    "aws_iam_role_policy_attachment",
    "aws_iam_user_policy_attachment",
    "aws_iam_group_policy_attachment",
    "aws_iam_policy_attachment",
    "aws_security_group_rule",
    "aws_route",
    "aws_route_table_association",
    "aws_lambda_permission",
    "aws_cloudwatch_log_subscription_filter",
    "aws_cloudwatch_event_target",
    "aws_backup_selection",
    "aws_eks_pod_identity_association",
    "aws_acm_certificate_validation",
    "aws_s3_bucket_acl",
    "aws_secretsmanager_secret_version",
    "aws_network_acl_rule",
    "aws_lb_listener_certificate",
    "random_password",
    "random_string",
    "random_bytes",
    "tls_private_key",
    "null_resource",
    "terraform_data",
    "time_sleep",
    "vercel_project_domain",
    "vercel_project_environment_variable",
    "kubectl_manifest",
}

# Resources with no remote object. Planning to create them is harmless.
NO_REMOTE_OBJECT_SAFE = {
    "aws_acm_certificate_validation",
    "time_sleep",
    "null_resource",  # flagged separately when it has provisioners
    "terraform_data",
}

# Local-only resources whose value can be recovered from consumers (see secrets.py).
RECOVERABLE_LOCAL = {"random_password", "random_string", "random_id", "random_bytes", "random_uuid", "random_integer", "random_pet"}

# Types whose import ID is the secret value itself.
SECRET_ID_TYPES = {"random_password", "random_string", "random_bytes"}


def shown_id(type_: str, rid: str | None) -> str | None:
    """The import ID as it may appear in logs, reports and command lines."""
    if rid is None or type_ not in SECRET_ID_TYPES:
        return rid
    return f"<redacted, {len(rid)} characters>"


# Local-only resources that cannot be imported at all.
UNRECOVERABLE = {"tls_private_key", "tls_self_signed_cert", "tls_cert_request", "tls_locally_signed_cert"}


def rule_id(type_: str, values: dict, unknown: dict | None, ctx: Ctx) -> str | None:
    r = RULES.get(type_)
    if not r:
        return None
    try:
        return r(V(values, unknown), ctx)
    except (KeyError, TypeError):
        return None
