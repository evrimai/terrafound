import io
import urllib.error

from terrafound.addr import parse
from terrafound.aws import Lookup
from terrafound.other import Others
from terrafound.plan import Pending, PlanIndex
from terrafound.resolve import AMBIGUOUS, LOOKUP_ERROR, RESOLVED, resolve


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
