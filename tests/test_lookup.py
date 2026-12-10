import io
import urllib.error

from terrafound import aws as AWS
from terrafound.addr import parse
from terrafound.aws import Lookup
from terrafound.other import Others
from terrafound.plan import Pending, PlanIndex
from terrafound.resolve import AMBIGUOUS, LOOKUP_ERROR, RESOLVED, WEAK, resolve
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


def test_weak_single_match_is_not_resolved():
    r = one(pending("aws_instance.web", "aws_instance", {}), aws=FakeAws(Lookup(["i-1"], "weak", "matched on tags only: Name=web")))
    assert (r.status, r.id, r.candidates, r.confidence) == (WEAK, None, ["i-1"], "weak")
    assert "tags only" in r.note


def test_matched_single_match_is_resolved_with_confidence():
    r = one(pending("aws_subnet.a", "aws_subnet", {}), aws=FakeAws(Lookup(["subnet-1"])))
    assert (r.status, r.id, r.confidence) == (RESOLVED, "subnet-1", "matched")


def test_rule_is_exact():
    r = one(pending("aws_iam_role.r", "aws_iam_role", {"name": "app"}))
    assert (r.status, r.id, r.confidence) == (RESOLVED, "app", "exact")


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
    p = pending("aws_acm_certificate.site", "aws_acm_certificate", {"domain_name": "example.com"})
    a = FakeAcm(CERTS, {"arn:cert/2": ["arn:aws:cloudfront::1:distribution/D1"]})
    got = AWS.l_acm(a, V(p.after), "us-east-1", p, acm_index({"arn": "arn:aws:cloudfront::1:distribution/D1"}))
    assert isinstance(got, Lookup) and got.candidates == ["arn:cert/2"]
    assert "distribution/D1" in got.evidence


def test_acm_stays_ambiguous_without_evidence():
    p = pending("aws_acm_certificate.site", "aws_acm_certificate", {"domain_name": "example.com"})
    a = FakeAcm(CERTS, {"arn:cert/2": ["arn:aws:cloudfront::1:distribution/OTHER"]})
    got = AWS.l_acm(a, V(p.after), "us-east-1", p, acm_index({"arn": "arn:aws:cloudfront::1:distribution/D1"}))
    assert sorted(got) == ["arn:cert/1", "arn:cert/2"]
