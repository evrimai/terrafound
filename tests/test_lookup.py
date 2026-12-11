import io
import urllib.error

from terrafound.addr import parse
from terrafound.aws import Lookup
from terrafound.other import Others
from terrafound.plan import Pending, PlanIndex
from terrafound.resolve import AMBIGUOUS, LOOKUP_ERROR, RESOLVED, resolve
from terrafound.rules import V


def pending(address, type_, after, provider="registry.terraform.io/hashicorp/aws"):
    return Pending(address=address, addr=parse(address), type=type_, provider=provider, after=after,
                   after_unknown={}, config=None, region="us-east-1")


class FakeAws:
    def __init__(self, result):
        self.result = result

    def lookup(self, p, idx):
        return self.result


def one(p, aws=None, others=None):
    return resolve([p], PlanIndex(raw={}), {}, ("111122223333", "aws"), aws=aws, others=others)[0]


def test_single_match_is_resolved():
    r = one(pending("aws_subnet.a", "aws_subnet", {}), aws=FakeAws(Lookup(["subnet-1"])))
    assert (r.status, r.id) == (RESOLVED, "subnet-1")


def test_lookup_error_is_reported():
    r = one(pending("aws_subnet.a", "aws_subnet", {}), aws=FakeAws(Lookup(error="aws lookup failed: AccessDenied")))
    assert (r.status, r.note) == (LOOKUP_ERROR, "aws lookup failed: AccessDenied")


def test_several_matches_are_ambiguous():
    r = one(pending("aws_subnet.a", "aws_subnet", {}), aws=FakeAws(Lookup(["subnet-1", "subnet-2"])))
    assert r.status == AMBIGUOUS and r.candidates == ["subnet-1", "subnet-2"]


def test_datadog_403_names_the_missing_scope(monkeypatch):
    def boom(url, headers):
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(b""))

    monkeypatch.setattr("terrafound.other._get", boom)
    monkeypatch.setenv("DD_API_KEY", "a")
    monkeypatch.setenv("DD_APP_KEY", "b")
    got = Others().lookup("datadog_monitor", {"name": "cpu"}, {})
    assert got.candidates == []
    assert got.error == "datadog lookup failed: 403 Forbidden (the application key needs the monitors_read scope)"


def test_tag_only_and_parentless_lookups_are_weak():
    from terrafound.aws import _weak_reason

    assert _weak_reason("aws_instance", V({"tags": {"Name": "web"}}))
    assert _weak_reason("aws_vpc", V({"tags": {"Name": "main"}}))
    assert not _weak_reason("aws_vpc", V({"cidr_block": "10.0.0.0/16", "tags": {"Name": "main"}}))
    assert _weak_reason("aws_route_table", V({"vpc_id": "vpc-1", "tags_all": {"env": "prod"}}))
    assert not _weak_reason("aws_route_table", V({"vpc_id": "vpc-1", "tags": {"Name": "private"}}))
    assert _weak_reason("aws_security_group", V({"name": "app"}, {"vpc_id": True}))
    assert not _weak_reason("aws_security_group", V({"name": "app", "vpc_id": "vpc-1"}))
    assert _weak_reason("aws_kms_key", V({"tags": {"a": "b"}}, {"tags_all": {"c": True}}))


def test_weak_single_match_needs_confirmation():
    from terrafound.resolve import NEEDS_CONFIRMATION

    r = one(pending("aws_instance.web", "aws_instance", {}), aws=FakeAws(Lookup(["i-1"], weak=True, evidence="tags only: Name=web")))
    assert (r.status, r.id, r.candidates) == (NEEDS_CONFIRMATION, None, ["i-1"])


def test_same_id_for_two_addresses_is_rejected():
    from terrafound.resolve import DUPLICATE, reject_duplicates

    res = resolve([pending("aws_route_table.a", "aws_route_table", {}), pending("aws_route_table.b", "aws_route_table", {})],
                  PlanIndex(raw={}), {}, None, aws=FakeAws(Lookup(["rtb-1"])))
    reject_duplicates(res, {}, {})
    assert [r.status for r in res] == [DUPLICATE, DUPLICATE]
    assert "aws_route_table.b" in res[0].note


def test_id_already_imported_elsewhere_is_rejected():
    from terrafound.resolve import DUPLICATE, reject_duplicates

    res = resolve([pending("aws_iam_role.b", "aws_iam_role", {"name": "app"})], PlanIndex(raw={}), {}, None)
    reject_duplicates(res, {"aws_iam_role.a": "app"}, {"aws_iam_role.a": res[0].scope})
    assert res[0].status == DUPLICATE


def test_same_name_in_two_regions_is_not_a_duplicate():
    from terrafound.resolve import reject_duplicates

    east = pending("aws_cloudwatch_log_group.east", "aws_cloudwatch_log_group", {"name": "/app/api"})
    west = pending("aws_cloudwatch_log_group.west", "aws_cloudwatch_log_group", {"name": "/app/api"})
    west.region = "us-west-2"
    res = resolve([east, west], PlanIndex(raw={}), {}, None)
    reject_duplicates(res, {}, {})
    assert [r.status for r in res] == [RESOLVED, RESOLVED]


def test_ids_entries_skip_the_duplicate_check():
    from terrafound.harvest import Harvested
    from terrafound.resolve import reject_duplicates

    ps = [pending("aws_route_table.a", "aws_route_table", {}), pending("aws_route_table.b", "aws_route_table", {})]
    h = {p.address: Harvested(p.address, "rtb-1", "ids:ids.txt:1", True) for p in ps}
    res = resolve(ps, PlanIndex(raw={}), h, None)
    reject_duplicates(res, {}, {})
    assert [r.status for r in res] == [RESOLVED, RESOLVED]


def test_untagged_vpc_on_cidr_alone_is_weak():
    from terrafound.aws import _matched_on, _weak_reason

    assert _weak_reason("aws_vpc", V({"cidr_block": "10.0.0.0/16"})) == "CIDR block 10.0.0.0/16 only (no tags)"
    v = V({"cidr_block": "10.0.0.0/16", "tags": {"Name": "main"}})
    assert not _weak_reason("aws_vpc", v)
    assert _matched_on("aws_vpc", v) == "CIDR block 10.0.0.0/16 and tags Name=main"


def test_same_id_in_two_modules_in_one_region_is_a_duplicate():
    from terrafound.resolve import DUPLICATE, reject_duplicates

    ps = [pending("module.a.aws_route_table.private", "aws_route_table", {}),
          pending("module.b.aws_route_table.private", "aws_route_table", {})]
    ps[0].config = {"provider_config_key": "module.a:aws"}
    ps[1].config = {"provider_config_key": "module.b:aws"}
    res = resolve(ps, PlanIndex(raw={}), {}, None, aws=FakeAws(Lookup(["rtb-1"])))
    reject_duplicates(res, {}, {})
    assert [r.status for r in res] == [DUPLICATE, DUPLICATE]


class FakeAcm:
    def __init__(self, certs, in_use):
        self.certs, self.in_use = certs, in_use

    def paginate(self, *a, **kw):
        return self.certs

    def client(self, service, region=None):
        return self

    def describe_certificate(self, CertificateArn):
        return {"Certificate": {"InUseBy": self.in_use.get(CertificateArn, [])}}


def acm_index(dist_before):
    raw = {
        "configuration": {"root_module": {"resources": [
            {"address": "aws_acm_certificate.site", "mode": "managed", "type": "aws_acm_certificate", "name": "site",
             "expressions": {}},
            {"address": "aws_cloudfront_distribution.site", "mode": "managed", "type": "aws_cloudfront_distribution",
             "name": "site", "expressions": {"viewer_certificate": [{"acm_certificate_arn": {
                 "references": ["aws_acm_certificate.site.arn", "aws_acm_certificate.site"]}}]}},
        ]}},
        "resource_changes": [
            {"address": "aws_cloudfront_distribution.site", "mode": "managed", "type": "aws_cloudfront_distribution",
             "change": {"actions": ["update"], "before": dist_before, "after": {}}},
        ],
    }
    return PlanIndex.load(raw)


CERTS = [{"CertificateArn": "arn:cert/1", "DomainName": "example.com", "Status": "ISSUED"},
         {"CertificateArn": "arn:cert/2", "DomainName": "example.com", "Status": "ISSUED"}]


def test_acm_prefers_the_cert_in_use_by_an_imported_consumer():
    from terrafound.aws import l_acm

    p = pending("aws_acm_certificate.site", "aws_acm_certificate", {"domain_name": "example.com"})
    a = FakeAcm(CERTS, {"arn:cert/2": ["arn:aws:cloudfront::1:distribution/D1"]})
    got = l_acm(a, V(p.after), "us-east-1", p, acm_index({"arn": "arn:aws:cloudfront::1:distribution/D1"}))
    assert isinstance(got, Lookup) and got.candidates == ["arn:cert/2"] and not got.weak
    assert "distribution/D1" in got.evidence


def test_acm_stays_ambiguous_without_evidence():
    from terrafound.aws import l_acm

    p = pending("aws_acm_certificate.site", "aws_acm_certificate", {"domain_name": "example.com"})
    a = FakeAcm(CERTS, {"arn:cert/2": ["arn:aws:cloudfront::1:distribution/OTHER"]})
    assert sorted(l_acm(a, V(p.after), "us-east-1", p, acm_index({"arn": "arn:aws:cloudfront::1:distribution/D1"}))) \
        == ["arn:cert/1", "arn:cert/2"]
    assert sorted(l_acm(a, V(p.after), "us-east-1", p, acm_index(None))) == ["arn:cert/1", "arn:cert/2"]


def test_new_aws_lookups_route53_hc_sns_sub_listener_rule():
    from terrafound.aws import l_listener_rule, l_route53_health_check, l_sns_subscription

    class FakeClient:
        def __init__(self, pages=None, rules=None):
            self._pages = pages or {}
            self._rules = rules or []

        def paginate(self, svc, region, op, key, **kw):
            return self._pages.get((svc, op), [])

        def client(self, svc, region=None):
            return self

        def describe_rules(self, ListenerArn):
            return {"Rules": self._rules}

    a = FakeClient(
        pages={
            ("route53", "list_health_checks"): [
                {"Id": "hc-1", "HealthCheckConfig": {"Type": "HTTPS", "FullyQualifiedDomainName": "api.evrim.ai", "Port": 443, "ResourcePath": "/health"}},
                {"Id": "hc-2", "HealthCheckConfig": {"Type": "HTTPS", "FullyQualifiedDomainName": "other.evrim.ai", "Port": 443, "ResourcePath": "/health"}},
            ],
            ("sns", "list_subscriptions_by_topic"): [
                {"SubscriptionArn": "arn:aws:sns:us-east-1:1:t:sub1", "Protocol": "email", "Endpoint": "oncall@evrim.ai"},
                {"SubscriptionArn": "PendingConfirmation", "Protocol": "email", "Endpoint": "pending@evrim.ai"},
            ],
        },
        rules=[
            {"RuleArn": "arn:rule/default", "Priority": "default"},
            {"RuleArn": "arn:rule/100", "Priority": "100"},
        ],
    )
    assert l_route53_health_check(a, V({"type": "HTTPS", "fqdn": "api.evrim.ai", "port": 443, "resource_path": "/health"}), "us-east-1", None, None) == ["hc-1"]
    assert l_sns_subscription(a, V({"topic_arn": "arn:aws:sns:us-east-1:1:t", "protocol": "email", "endpoint": "TFNDVAR00oncall_email"}), "us-east-1", None, None) == ["arn:aws:sns:us-east-1:1:t:sub1"]
    assert l_sns_subscription(a, V({"topic_arn": "arn:aws:sns:us-east-1:1:t", "protocol": "email", "endpoint": "other@evrim.ai"}), "us-east-1", None, None) == []
    assert l_listener_rule(a, V({"listener_arn": "arn:listener/1", "priority": 100}), "us-east-1", None, None) == ["arn:rule/100"]


def test_wafv2_lookups():
    from terrafound.aws import LOOKUPS

    class FakeWaf:
        def client(self, svc, region=None):
            return self

        def list_web_acls(self, Scope, NextMarker=None):
            return {"WebACLs": [{"Id": "acl-1", "Name": "evrim-production-waf"}]}

        def list_ip_sets(self, Scope, NextMarker=None):
            return {"IPSets": [{"Id": "ip-1", "Name": "incident-blocked-ips"}]}

    w = FakeWaf()
    assert LOOKUPS["aws_wafv2_web_acl"](w, V({"name": "evrim-production-waf", "scope": "REGIONAL"}), "us-east-1", None, None) == ["acl-1/evrim-production-waf/REGIONAL"]
    assert LOOKUPS["aws_wafv2_ip_set"](w, V({"name": "incident-blocked-ips", "scope": "REGIONAL"}), "us-east-1", None, None) == ["ip-1/incident-blocked-ips/REGIONAL"]


def test_vercel_lookup_passes_resource_team_id_and_caches(monkeypatch):
    seen = []

    def fake_get(url, headers):
        seen.append(url)
        if "/v9/projects/squid-ui?" in url:
            return {"id": "prj_123"}
        if "/v9/projects/prj_123/env?" in url:
            return {"envs": [
                {"id": "env_1", "key": "SQUID_UI_API_URL", "target": ["production", "preview"]},
                {"id": "env_2", "key": "SQUID_UI_SESSION_SECRET", "target": ["production", "preview"]},
            ]}
        return {}

    monkeypatch.setattr("terrafound.other._get", fake_get)
    monkeypatch.setenv("VERCEL_API_TOKEN", "tok")
    monkeypatch.delenv("VERCEL_TEAM_ID", raising=False)
    monkeypatch.delenv("VERCEL_TEAM", raising=False)
    o = Others()
    p = o.lookup("vercel_project", {"team_id": "team_abc", "name": "squid-ui"}, {})
    assert p.candidates == ["team_abc/prj_123"]
    e1 = o.lookup("vercel_project_environment_variable", {"team_id": "team_abc", "project_id": "prj_123", "key": "SQUID_UI_API_URL", "target": ["production", "preview"]}, {})
    e2 = o.lookup("vercel_project_environment_variable", {"team_id": "team_abc", "project_id": "prj_123", "key": "SQUID_UI_SESSION_SECRET", "target": ["production", "preview"]}, {})
    assert e1.candidates == ["team_abc/prj_123/env_1"]
    assert e2.candidates == ["team_abc/prj_123/env_2"]
    assert all("teamId=team_abc" in u for u in seen)
    assert len(seen) == 2  # env list cached across both env var lookups


def test_temporalcloud_lookups(monkeypatch):
    def fake_get(url, headers):
        assert headers["Authorization"] == "Bearer tc-tok"
        if "/cloud/namespaces" in url:
            return {"namespaces": [{"namespace": "fleet.acct1", "spec": {"name": "fleet"}}]}
        if "/cloud/service-accounts" in url:
            return {"serviceAccount": [{"id": "sa-1", "spec": {"name": "fleet_sa"}}]}
        if "/cloud/api-keys" in url:
            assert "owner_type=OWNER_TYPE_SERVICE_ACCOUNT" in url
            return {"apiKeys": [{"id": "ak-1", "spec": {"displayName": "fleet-api-2027", "ownerId": "sa-1"}}]}
        return {}

    monkeypatch.setattr("terrafound.other._get", fake_get)
    monkeypatch.setenv("TEMPORAL_CLOUD_API_KEY", "tc-tok")
    o = Others()
    assert o.lookup("temporalcloud_namespace", {"name": "fleet"}, {}).candidates == ["fleet.acct1"]
    assert o.lookup("temporalcloud_service_account", {"name": "fleet_sa"}, {}).candidates == ["sa-1"]
    assert o.lookup("temporalcloud_apikey", {"display_name": "fleet-api-2027", "owner_id": "sa-1", "owner_type": "service-account"}, {}).candidates == ["ak-1"]


def test_lb_and_tg_name_prefix_default_sg_nacl_iam_key_and_eip_consumer():
    from terrafound.aws import l_default_sg, l_eip, l_iam_access_key, l_lb, l_network_acl, l_tg

    class FakeAwsClient:
        def paginate(self, svc, region, op, key, **kw):
            if (svc, op) == ("elbv2", "describe_load_balancers"):
                return [
                    {"LoadBalancerArn": "arn:lb/1", "LoadBalancerName": "ltllm-202601", "Type": "application", "Scheme": "internet-facing"},
                    {"LoadBalancerArn": "arn:lb/2", "LoadBalancerName": "other-1", "Type": "application", "Scheme": "internet-facing"},
                ]
            if (svc, op) == ("elbv2", "describe_target_groups"):
                return [
                    {"TargetGroupArn": "arn:tg/1", "TargetGroupName": "ltllm-202601", "VpcId": "vpc-1", "Port": 4000, "Protocol": "HTTP", "TargetType": "ip"},
                ]
            if (svc, op) == ("ec2", "describe_security_groups"):
                return [{"GroupId": "sg-default"}]
            if (svc, op) == ("ec2", "describe_network_acls"):
                return [
                    {"NetworkAclId": "acl-default", "IsDefault": True},
                    {"NetworkAclId": "acl-custom", "IsDefault": False},
                ]
            if (svc, op) == ("iam", "list_access_keys"):
                return [
                    {"AccessKeyId": "AKIAACTIVE", "Status": "Active"},
                    {"AccessKeyId": "AKIAINACTIVE", "Status": "Inactive"},
                ]
            return []

    a = FakeAwsClient()
    assert l_lb(a, V({"name_prefix": "ltllm-", "load_balancer_type": "application", "internal": False}), "us-east-1", None, None) == ["arn:lb/1"]
    assert l_tg(a, V({"name_prefix": "ltllm-", "vpc_id": "vpc-1", "port": 4000, "protocol": "HTTP", "target_type": "ip"}), "us-east-1", None, None) == ["arn:tg/1"]
    assert l_default_sg(a, V({"vpc_id": "vpc-1"}), "us-east-1", None, None) == ["sg-default"]
    assert l_network_acl(a, V({"vpc_id": "vpc-1", "tags": {"Name": "dbx"}}), "us-east-1", None, None) == ["acl-custom"]
    assert l_iam_access_key(a, V({"user": "reader"}), "us-east-1", None, None) == ["AKIAACTIVE"]

    # EIP reverse-lookup from already-imported aws_nat_gateway consumer
    raw = {
        "configuration": {"root_module": {"resources": [
            {"address": "aws_eip.nat", "mode": "managed", "type": "aws_eip", "name": "nat", "expressions": {}},
            {"address": "aws_nat_gateway.this", "mode": "managed", "type": "aws_nat_gateway", "name": "this",
             "expressions": {"allocation_id": {"references": ["aws_eip.nat[0].id", "aws_eip.nat"]}}},
        ]}},
        "resource_changes": [
            {"address": "aws_nat_gateway.this[0]", "mode": "managed", "type": "aws_nat_gateway",
             "change": {"actions": ["update"], "before": {"allocation_id": "eipalloc-111"}, "after": {}}},
            {"address": "aws_nat_gateway.this[1]", "mode": "managed", "type": "aws_nat_gateway",
             "change": {"actions": ["update"], "before": {"allocation_id": "eipalloc-222"}, "after": {}}},
        ],
    }
    idx = PlanIndex.load(raw)
    p0 = pending("aws_eip.nat[0]", "aws_eip", {})
    p1 = pending("aws_eip.nat[1]", "aws_eip", {})
    got0 = l_eip(a, V({}), "us-east-1", p0, idx)
    got1 = l_eip(a, V({}), "us-east-1", p1, idx)
    assert isinstance(got0, Lookup) and got0.candidates == ["eipalloc-111"] and not got0.weak
    assert isinstance(got1, Lookup) and got1.candidates == ["eipalloc-222"] and not got1.weak


def test_name_prefix_lookups_for_eks_resources():
    from terrafound.aws import l_eks_node_group, l_iam_policy, l_iam_role, l_launch_template, l_sg

    class FakeEksAws:
        def paginate(self, svc, region, op, key, **kw):
            if (svc, op) == ("ec2", "describe_security_groups"):
                return [{"GroupId": "sg-node", "GroupName": "evrim-eks-cluster-node-202510", "Description": "EKS node"}]
            if (svc, op) == ("iam", "list_roles"):
                return [{"RoleName": "evrim-eks-cluster-cluster-202510", "Path": "/"}]
            if (svc, op) == ("iam", "list_policies"):
                return [{"PolicyName": "evrim-eks-encryption-202510", "Path": "/", "Arn": "arn:aws:iam::1:policy/evrim-eks-encryption-202510"}]
            if (svc, op) == ("eks", "list_nodegroups"):
                return ["karpenter-202510", "fleet-202510"]
            if (svc, op) == ("ec2", "describe_launch_templates"):
                return [{"LaunchTemplateId": "lt-123", "LaunchTemplateName": "karpenter-202510"}]
            return []

    a = FakeEksAws()
    assert l_sg(a, V({"name_prefix": "evrim-eks-cluster-node-", "vpc_id": "vpc-1"}), "us-east-1", None, None) == ["sg-node"]
    assert l_iam_role(a, V({"name_prefix": "evrim-eks-cluster-cluster-"}), "us-east-1", None, None) == ["evrim-eks-cluster-cluster-202510"]
    assert l_iam_policy(a, V({"name_prefix": "evrim-eks-encryption-"}), "us-east-1", None, None) == ["arn:aws:iam::1:policy/evrim-eks-encryption-202510"]
    assert l_eks_node_group(a, V({"cluster_name": "evrim-eks-cluster", "node_group_name_prefix": "karpenter-"}), "us-east-1", None, None) == ["evrim-eks-cluster:karpenter-202510"]
    assert l_launch_template(a, V({"name_prefix": "karpenter-"}), "us-east-1", None, None) == ["lt-123"]


def test_event_rule_name_prefix_lookup():
    from terrafound.aws import l_event_rule

    class FakeEvents:
        def paginate(self, svc, region, op, key, **kw):
            assert (svc, op) == ("events", "list_rules")
            return [{"Name": kw["NamePrefix"] + "202510"}]

    e = FakeEvents()
    assert l_event_rule(e, V({"name_prefix": "KarpenterSpot-"}), "us-east-1", None, None) == ["KarpenterSpot-202510"]
    assert l_event_rule(e, V({"name_prefix": "KarpenterSpot-", "event_bus_name": "custom"}), "us-east-1", None, None) == ["custom/KarpenterSpot-202510"]


def test_disambiguate_multiple_nat_gateways_and_vpc_endpoints():
    from terrafound.aws import l_nat, l_vpce

    class FakeEc2:
        def paginate(self, svc, region, op, key, **kw):
            if op == "describe_nat_gateways":
                return [
                    {
                        "NatGatewayId": "nat-main",
                        "ConnectivityType": "public",
                        "NatGatewayAddresses": [{"AllocationId": "eipalloc-main"}],
                        "Tags": [{"Key": "Name", "Value": "evrim-vpc-dev-us-east-1a"}],
                    },
                    {
                        "NatGatewayId": "nat-browser",
                        "ConnectivityType": "public",
                        "NatGatewayAddresses": [{"AllocationId": "eipalloc-browser"}],
                        "Tags": [{"Key": "Name", "Value": "evrim-vpc-dev-fleet-browser-egress-nat"}],
                    },
                ]
            if op == "describe_vpc_endpoints":
                return [
                    {
                        "VpcEndpointId": "vpce-main-s3",
                        "VpcEndpointType": "Gateway",
                        "RouteTableIds": ["rtb-1", "rtb-2"],
                        "Tags": [{"Key": "Name", "Value": "evrim-s3-gateway-endpoint"}],
                    },
                    {
                        "VpcEndpointId": "vpce-browser-s3",
                        "VpcEndpointType": "Gateway",
                        "RouteTableIds": ["rtb-browser"],
                        "Tags": [{"Key": "Name", "Value": "evrim-fleet-browser-s3-gateway-endpoint"}],
                    },
                ]
            return []

    a = FakeEc2()
    # NAT gateway disambiguates by allocation_id or tags (even when allocation_id is unknown)
    assert l_nat(a, V({"subnet_id": "subnet-1a", "allocation_id": "eipalloc-browser"}), "us-east-1", None, None) == ["nat-browser"]
    assert l_nat(a, V({"subnet_id": "subnet-1a", "tags": {"Name": "evrim-vpc-dev-us-east-1a"}}), "us-east-1", None, None) == ["nat-main"]
    # Without distinguishing attrs, both are returned so resolve marks it ambiguous instead of guessing
    assert l_nat(a, V({"subnet_id": "subnet-1a"}), "us-east-1", None, None) == ["nat-main", "nat-browser"]

    # VPC endpoint disambiguates by route_table_ids or tags (even when route_table_ids are still unknown)
    assert l_vpce(a, V({"vpc_id": "vpc-1", "service_name": "com.amazonaws.us-east-1.s3", "route_table_ids": ["rtb-2", "rtb-1"]}), "us-east-1", None, None) == ["vpce-main-s3"]
    assert l_vpce(
        a,
        V(
            {"vpc_id": "vpc-1", "service_name": "com.amazonaws.us-east-1.s3", "route_table_ids": [None], "tags": {"Name": "evrim-fleet-browser-s3-gateway-endpoint"}},
            {"route_table_ids": [True]},
        ),
        "us-east-1",
        None,
        None,
    ) == ["vpce-browser-s3"]
    assert l_vpce(a, V({"vpc_id": "vpc-1", "service_name": "com.amazonaws.us-east-1.s3"}), "us-east-1", None, None) == ["vpce-main-s3", "vpce-browser-s3"]
