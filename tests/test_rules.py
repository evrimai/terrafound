import pytest

from terrafound.rules import RULES, STATE_ID_NOT_IMPORTABLE, Ctx, rule_id

CTX = Ctx(account_id="111122223333", partition="aws", region="us-east-1")


@pytest.mark.parametrize(
    "type_,values,want",
    [
        ("aws_iam_role", {"name": "app"}, "app"),
        ("aws_iam_role_policy", {"role": "app", "name": "inline"}, "app:inline"),
        ("aws_iam_role_policy_attachment", {"role": "app", "policy_arn": "arn:aws:iam::aws:policy/ReadOnlyAccess"},
         "app/arn:aws:iam::aws:policy/ReadOnlyAccess"),
        ("aws_iam_policy", {"name": "read", "path": "/"}, "arn:aws:iam::111122223333:policy/read"),
        ("aws_iam_policy", {"name": "read", "path": "/team/"}, "arn:aws:iam::111122223333:policy/team/read"),
        ("aws_iam_policy", {"arn": "arn:aws:iam::1:policy/x", "name": "read"}, "arn:aws:iam::1:policy/x"),
        ("aws_iam_openid_connect_provider", {"url": "https://token.actions.githubusercontent.com"},
         "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com"),
        ("aws_sns_topic", {"name": "alerts"}, "arn:aws:sns:us-east-1:111122223333:alerts"),
        ("aws_s3_bucket", {"bucket": "logs"}, "logs"),
        ("aws_s3_bucket_versioning", {"bucket": "logs"}, "logs"),
        ("aws_s3_bucket_versioning", {"bucket": "logs", "expected_bucket_owner": "111122223333"}, "logs,111122223333"),
        ("aws_s3_bucket_acl", {"bucket": "logs", "acl": "private"}, "logs,private"),
        ("aws_s3_object", {"bucket": "b", "key": "k/v.txt"}, "b/k/v.txt"),
        ("aws_cloudwatch_event_rule", {"name": "r"}, "r"),
        ("aws_cloudwatch_event_rule", {"name": "r", "event_bus_name": "default"}, "r"),
        ("aws_cloudwatch_event_rule", {"name": "r", "event_bus_name": "bus"}, "bus/r"),
        ("aws_cloudwatch_event_target", {"rule": "r", "target_id": "t"}, "default/r/t"),
        ("aws_route53_record", {"zone_id": "Z1", "name": "a.example.com", "type": "A"}, "Z1_a.example.com_A"),
        ("aws_route53_record", {"zone_id": "Z1", "name": "a", "type": "A", "set_identifier": "w"}, "Z1_a_A_w"),
        ("aws_route", {"route_table_id": "rtb-1", "destination_cidr_block": "0.0.0.0/0"}, "rtb-1_0.0.0.0/0"),
        ("aws_route_table_association", {"route_table_id": "rtb-1", "subnet_id": "subnet-1"}, "subnet-1/rtb-1"),
        ("aws_default_network_acl", {"default_network_acl_id": "acl-def"}, "acl-def"),
        ("aws_default_route_table", {"default_route_table_id": "rtb-def"}, "rtb-def"),
        ("aws_security_group_rule",
         {"security_group_id": "sg-1", "type": "ingress", "protocol": "tcp", "from_port": 443, "to_port": 443,
          "cidr_blocks": ["10.0.0.0/8", "192.168.0.0/16"]},
         "sg-1_ingress_tcp_443_443_10.0.0.0/8_192.168.0.0/16"),
        ("aws_security_group_rule",
         {"security_group_id": "sg-1", "type": "egress", "protocol": "-1", "from_port": 0, "to_port": 0, "self": True},
         "sg-1_egress_-1_0_0_self"),
        ("aws_lambda_permission", {"function_name": "fn", "statement_id": "s"}, "fn/s"),
        ("aws_lambda_permission", {"function_name": "fn", "statement_id": "s", "qualifier": "live"}, "fn:live/s"),
        ("aws_secretsmanager_secret_version", {"secret_id": "arn:s", "version_id": "v1"}, "arn:s|v1"),
        ("aws_budgets_budget", {"name": "monthly"}, "111122223333:monthly"),
        ("aws_eks_node_group", {"cluster_name": "c", "node_group_name": "ng"}, "c:ng"),
        ("aws_sqs_queue", {"url": "https://sqs.us-east-1.amazonaws.com/1/q"}, "https://sqs.us-east-1.amazonaws.com/1/q"),
        ("aws_sqs_queue_policy", {"queue_url": "https://sqs.us-east-1.amazonaws.com/1/q"}, "https://sqs.us-east-1.amazonaws.com/1/q"),
        ("aws_iam_account_password_policy", {}, "iam-account-password-policy"),
        ("aws_api_gateway_account", {}, "api-gateway-account"),
        ("aws_apigatewayv2_domain_name", {"domain_name": "api.example.com"}, "api.example.com"),
        ("aws_ec2_tag", {"resource_id": "vol-123", "key": "Backup"}, "vol-123,Backup"),
        ("aws_network_acl_rule", {"network_acl_id": "acl-1", "rule_number": 100, "protocol": "tcp", "egress": False}, "acl-1:100:tcp:false"),
        ("aws_network_acl_rule", {"network_acl_id": "acl-1", "rule_number": 200, "protocol": "-1", "egress": True}, "acl-1:200:-1:true"),
        ("aws_lb_listener_certificate", {"listener_arn": "arn:l", "certificate_arn": "arn:c"}, "arn:l_arn:c"),
        ("aws_wafv2_web_acl_association", {"resource_arn": "arn:alb", "web_acl_arn": "arn:waf"}, "arn:waf,arn:alb"),
        ("aws_wafv2_web_acl_logging_configuration", {"resource_arn": "arn:waf"}, "arn:waf"),
        ("aws_codeartifact_domain", {"domain": "acme"}, "arn:aws:codeartifact:us-east-1:111122223333:domain/acme"),
        ("aws_codeartifact_repository", {"domain": "acme", "repository": "private-py"}, "arn:aws:codeartifact:us-east-1:111122223333:repository/acme/private-py"),
        ("tailscale_acl", {}, "acl"),
        ("kubernetes_namespace", {"metadata": [{"name": "analytics"}]}, "analytics"),
        ("kubernetes_storage_class_v1", {"metadata": [{"name": "gp3"}]}, "gp3"),
        ("kubernetes_secret", {"metadata": [{"name": "app-secret", "namespace": "prod"}]}, "prod/app-secret"),
        ("kubernetes_secret", {"metadata": [{"name": "app-secret"}]}, "default/app-secret"),
        ("kubernetes_ingress_v1", {"metadata": [{"name": "web", "namespace": "app"}]}, "app/web"),
        ("helm_release", {"name": "analytics", "namespace": "analytics"}, "analytics/analytics"),
        ("helm_release", {"name": "redis"}, "default/redis"),
        ("kubectl_manifest", {
            "yaml_body": "apiVersion: elbv2.k8s.aws/v1beta1\nkind: TargetGroupBinding\nmetadata:\n  name: api-tgb\n  namespace: prod\nspec:\n  targetType: ip\n"
        }, "elbv2.k8s.aws/v1beta1//TargetGroupBinding//api-tgb//prod"),
        ("kubectl_manifest", {
            "yaml_body": "apiVersion: v1\nkind: Namespace\nmetadata:\n  name: custom\n"
        }, "v1//Namespace//custom"),
    ],
)
def test_rule(type_, values, want):
    assert rule_id(type_, values, None, CTX) == want


@pytest.mark.parametrize(
    "type_,values,unknown",
    [
        ("aws_iam_role", {"name": None}, {"name": True}),
        ("aws_iam_role", {"name": ""}, None),
        ("aws_iam_role_policy", {"role": "app"}, {"name": True}),
        ("aws_route_table_association", {"subnet_id": "subnet-1"}, {"route_table_id": True}),
        ("aws_security_group_rule", {"security_group_id": "sg-1", "type": "ingress", "protocol": "tcp",
                                     "from_port": 443, "to_port": 443}, None),
        ("aws_sqs_queue", {"name": "q"}, {"url": True}),
    ],
)
def test_rule_needs_known_values(type_, values, unknown):
    assert rule_id(type_, values, unknown, CTX) is None


def test_account_rules_need_an_account():
    assert rule_id("aws_iam_policy", {"name": "read"}, None, Ctx(account_id=None)) is None
    assert rule_id("aws_sns_topic", {"name": "t"}, None, Ctx(account_id="1", region=None)) is None


def test_unknown_type():
    assert rule_id("google_storage_bucket", {"name": "b"}, None, CTX) is None


def test_every_rule_is_callable_with_empty_values():
    for type_ in RULES:
        rule_id(type_, {}, None, CTX)


def test_synthetic_id_types_have_rules_where_possible():
    for t in ("aws_iam_role_policy_attachment", "aws_security_group_rule", "aws_route", "aws_route_table_association",
              "aws_lambda_permission", "aws_cloudwatch_event_target", "aws_s3_bucket_acl",
              "aws_secretsmanager_secret_version"):
        assert t in STATE_ID_NOT_IMPORTABLE
        assert t in RULES


def test_secret_ids_are_redacted():
    from terrafound.resolve import Resolution
    from terrafound.rules import shown_id

    assert shown_id("random_password", "hunter2") == "<redacted, 7 characters>"
    assert shown_id("aws_vpc", "vpc-1") == "vpc-1"
    r = Resolution("random_password.a", "random_password", "resolved", "hunter2", "ids:x")
    assert "hunter2" not in str(r.to_json())
