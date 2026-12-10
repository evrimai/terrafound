import base64
import urllib.parse

from terrafound.addr import parse
from terrafound.localvals import _sentinel, _to_import_id, scan
from terrafound.plan import Pending


def pending(address, type_, after):
    return Pending(address=address, addr=parse(address), type=type_, provider="registry.terraform.io/hashicorp/random",
                   after=after, after_unknown={}, config=None, region=None)


def change(address, before, after, type_="aws_ssm_parameter"):
    return {"address": address, "type": type_, "change": {"actions": ["update"], "before": before, "after": after}}


def test_scan_reads_value_at_sentinel_position():
    plan = {"resource_changes": [
        change("aws_ssm_parameter.api",
               {"value": "https://svc:REAL%21pw@api.internal/v1"},
               {"value": "https://svc:SENTINEL@api.internal/v1"}),
    ]}
    assert scan(plan, {"pw": "SENTINEL"}) == {"pw": {"REAL%21pw": {"aws_ssm_parameter.api.value"}}}


def test_scan_nested_paths_and_multiple_consumers():
    plan = {"resource_changes": [
        change("aws_ecs_task_definition.app",
               {"env": [{"name": "A", "value": "x"}, {"name": "KEY", "value": "live-key"}]},
               {"env": [{"name": "A", "value": "x"}, {"name": "KEY", "value": "SENT"}]}),
        change("aws_ssm_parameter.k", {"value": "live-key"}, {"value": "SENT"}),
    ]}
    assert scan(plan, {"k": "SENT"}) == {
        "k": {"live-key": {"aws_ecs_task_definition.app.env.1.value", "aws_ssm_parameter.k.value"}}
    }


def test_scan_skips_mismatched_prefix_random_resources_and_creates():
    plan = {"resource_changes": [
        change("aws_ssm_parameter.a", {"value": "other:live"}, {"value": "prefix:SENT"}),
        change("random_password.p", {"result": "live"}, {"result": "SENT"}, type_="random_password"),
        {"address": "aws_ssm_parameter.new", "type": "aws_ssm_parameter",
         "change": {"actions": ["create"], "before": None, "after": {"value": "SENT"}}},
    ]}
    assert scan(plan, {"k": "SENT"}) == {}


def test_scan_ignores_sentinel_appearing_twice():
    plan = {"resource_changes": [change("aws_ssm_parameter.a", {"value": "a-b"}, {"value": "SENT-SENT"})]}
    assert scan(plan, {"k": "SENT"}) == {}


def test_password_sentinel_and_urlencoded_value():
    p = pending("random_password.api", "random_password", {"length": 24})
    pr = _sentinel(p, 0)
    assert len(pr.sentinel) == 24 and pr.sentinel.startswith("TFND000")
    live = "ab!c#d%e-f_gh12345678901"
    assert _to_import_id(pr, "raw", live) == live
    assert _to_import_id(pr, "raw", urllib.parse.quote(live, safe="")) == live
    assert _to_import_id(pr, "raw", "too-short") is None


def test_short_password_has_no_sentinel():
    assert _sentinel(pending("random_password.p", "random_password", {"length": 8}), 0) is None


def test_random_id_forms_round_trip():
    p = pending("random_id.seal", "random_id", {"byte_length": 32})
    pr = _sentinel(p, 3)
    assert set(pr.forms) == {"b64_url", "b64_std", "hex", "dec"}
    raw = bytes(range(200, 232))
    want = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    assert _to_import_id(pr, "b64_url", want) == want
    assert _to_import_id(pr, "b64_std", base64.b64encode(raw).decode()) == want
    assert _to_import_id(pr, "hex", raw.hex()) == want
    assert _to_import_id(pr, "dec", str(int.from_bytes(raw, "big"))) == want


def test_random_id_sentinel_forms_decode_to_sentinel():
    pr = _sentinel(pending("random_id.seal", "random_id", {"byte_length": 16}), 1)
    for form, s in pr.forms.items():
        assert _to_import_id(pr, form, s) == pr.sentinel


def test_random_id_rejects_wrong_length_and_garbage():
    pr = _sentinel(pending("random_id.seal", "random_id", {"byte_length": 32}), 0)
    assert _to_import_id(pr, "hex", "abcd") is None
    assert _to_import_id(pr, "hex", "zz" * 32) is None
    assert _to_import_id(pr, "b64_std", "!!!") is None
    assert _to_import_id(pr, "dec", str(2 ** 300)) is None
