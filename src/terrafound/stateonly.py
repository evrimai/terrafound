"""Arguments that exist only in Terraform state and never reach the cloud API.

`import` can't read them back, so it leaves the provider default (usually null), and the next
plan shows an in-place update that changes nothing real. Setting them in state to the configured
value is exactly what a first apply would do, without the noise in the review.
"""

from __future__ import annotations

from .plan import Pending
from .tf import Terraform, state_instances

STATE_ONLY: dict[str, list[str]] = {
    "aws_s3_bucket": ["force_destroy"],
    "aws_iam_role": ["force_detach_policies"],
    "aws_iam_user": ["force_destroy"],
    "aws_iam_group_membership": [],
    "aws_secretsmanager_secret": ["recovery_window_in_days", "force_overwrite_replica_secret"],
    "aws_kms_key": ["deletion_window_in_days", "bypass_policy_lockout_safety_check"],
    "aws_kms_replica_key": ["deletion_window_in_days", "bypass_policy_lockout_safety_check"],
    "aws_rds_cluster": ["skip_final_snapshot", "final_snapshot_identifier", "apply_immediately",
                        "allow_major_version_upgrade", "delete_automated_backups"],
    "aws_rds_cluster_instance": ["apply_immediately"],
    "aws_db_instance": ["skip_final_snapshot", "final_snapshot_identifier", "apply_immediately",
                        "allow_major_version_upgrade", "delete_automated_backups"],
    "aws_elasticache_replication_group": ["apply_immediately", "final_snapshot_identifier"],
    "aws_elasticache_cluster": ["apply_immediately", "final_snapshot_identifier"],
    "aws_ecr_repository": ["force_delete"],
    "aws_cloudwatch_log_group": ["skip_destroy"],
    "aws_ssm_parameter": ["overwrite"],
    "aws_sqs_queue": [],
    "aws_eks_cluster": ["access_config.bootstrap_cluster_creator_admin_permissions"],
    "aws_eks_addon": ["resolve_conflicts_on_create", "resolve_conflicts_on_update", "preserve"],
    "aws_acm_certificate": ["early_renewal_duration"],
    "aws_cloudfront_distribution": ["retain_on_delete", "wait_for_deployment"],
    "aws_cloudfront_function": ["publish"],
    "aws_instance": ["user_data_replace_on_change"],
    "aws_launch_template": ["update_default_version"],
    "aws_lambda_function": ["publish", "skip_destroy", "replace_security_groups_on_destroy"],
    "aws_backup_vault": ["force_destroy"],
    "aws_route53_zone": ["force_destroy"],
    "aws_vpc_endpoint": ["auto_accept"],
    "aws_ecs_service": ["wait_for_steady_state", "force_new_deployment"],
    "aws_eip": ["associate_with_private_ip"],
    "aws_nat_gateway": [],
    "aws_security_group": ["revoke_rules_on_delete"],
    "aws_sns_topic_subscription": ["confirmation_timeout_in_minutes", "endpoint_auto_confirms"],
    "aws_iam_policy_attachment": [],
    "kubernetes_secret": ["wait_for_service_account_token"],
    "kubernetes_secret_v1": ["wait_for_service_account_token"],
    "kubernetes_deployment": ["wait_for_rollout"],
    "kubernetes_deployment_v1": ["wait_for_rollout"],
    "kubernetes_service": ["wait_for_load_balancer"],
    "kubernetes_service_v1": ["wait_for_load_balancer"],
    "kubectl_manifest": [
        "apply_only",
        "field_manager",
        "force_conflicts",
        "override_namespace",
        "server_side_apply",
        "validate_schema",
        "wait",
        "wait_for_rollout",
    ],
}
STATE_ONLY = {k: v for k, v in STATE_ONLY.items() if v}
COMMON = ["timeouts"]


def _patch_nested(attrs: dict, p: Pending, block: str, key: str) -> int:
    """`block.key` for a nested block, which state and plans hold as a list of objects."""
    have, want = attrs.get(block), p.after.get(block)
    unknown = p.after_unknown.get(block)
    if not isinstance(have, list) or not isinstance(want, list) or len(have) != len(want) or unknown is True:
        return 0
    n = 0
    for i, (h, w) in enumerate(zip(have, want)):
        u = unknown[i] if isinstance(unknown, list) and i < len(unknown) else {}
        if isinstance(h, dict) and isinstance(w, dict) and key in w and not (isinstance(u, dict) and u.get(key)) \
                and h.get(key) != w[key]:
            h[key] = w[key]
            n += 1
    return n


def _tags_only_differ_in_state(attrs: dict, p: Pending) -> bool:
    """Import splits live tags into `tags` minus the provider's default_tags. When the config repeats
    a default tag key in `tags`, the plan shows an update to `tags` that sends nothing to the API.
    That is only true when the live `tags_all` already equals the planned one."""
    want, planned_all = p.after.get("tags"), p.after.get("tags_all")
    if p.after_unknown.get("tags") or p.after_unknown.get("tags_all"):
        return False
    return (isinstance(want, dict) and isinstance(planned_all, dict) and attrs.get("tags_all") == planned_all
            and (attrs.get("tags") or {}) != want)


def patch(tf: Terraform, pendings: dict[str, Pending], addresses: set[str]) -> int:
    st = tf.read_state()
    if not st:
        return 0
    insts = state_instances(st)
    changed = 0
    for a in addresses:
        p = pendings.get(a)
        if not p or a not in insts:
            continue
        attrs = insts[a][1].setdefault("attributes", {})
        for k in STATE_ONLY.get(p.type, []) + COMMON:
            if "." in k:
                n = _patch_nested(attrs, p, *k.split(".", 1))
                if n:
                    tf.state_edits.setdefault(a, set()).add(k)
                changed += n
                continue
            if k in p.after and not p.after_unknown.get(k) and attrs.get(k) != p.after[k]:
                attrs[k] = p.after[k]
                tf.state_edits.setdefault(a, set()).add(k)
                changed += 1
        if _tags_only_differ_in_state(attrs, p):
            attrs["tags"] = p.after["tags"]
            tf.state_edits.setdefault(a, set()).add("tags")
            changed += 1
    if changed:
        tf.write_state(st)
    return changed
