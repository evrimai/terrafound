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


def test_scan_recovers_multiple_secrets_from_json_payload():
    import json

    live_json = json.dumps({
        "CLICKHOUSE_PASSWORD": "ch-real-password",
        "CLICKHOUSE_RO_PASSWORD": "ch-real-password",
        "DATABASE_URL": "db+driver://appuser:pg-real-password@db.example.internal:5432/appdb",
        "POSTGRES_PASSWORD": "pg-real-password",
        "NEXTAUTH_SECRET": "na-real-secret",
    })
    plan_json = json.dumps({
        "CLICKHOUSE_PASSWORD": "TFND000ZqZqZq",
        "CLICKHOUSE_RO_PASSWORD": "TFND000ZqZqZq",
        "DATABASE_URL": "db+driver://appuser:TFND001ZqZqZq@db.example.internal:5432/appdb",
        "POSTGRES_PASSWORD": "TFND001ZqZqZq",
        "NEXTAUTH_SECRET": "TFND002ZqZqZq",
    })
    plan = {"resource_changes": [
        change("aws_secretsmanager_secret_version.creds",
               {"secret_string": live_json}, {"secret_string": plan_json},
               type_="aws_secretsmanager_secret_version"),
    ]}
    got = scan(plan, {"ch": "TFND000ZqZqZq", "pg": "TFND001ZqZqZq", "na": "TFND002ZqZqZq"})
    assert list(got["ch"]) == ["ch-real-password"]
    assert list(got["pg"]) == ["pg-real-password"]
    assert list(got["na"]) == ["na-real-secret"]


def test_scan_recovers_multi_sentinel_compound_string():
    plan = {"resource_changes": [
        change("kubernetes_secret.modal",
               {"data": {"api-key": "ak-12345.as-67890"}},
               {"data": {"api-key": "TFNDVAR00id.TFNDVAR01sec"}},
               type_="kubernetes_secret"),
    ]}
    got = scan(plan, {"id": "TFNDVAR00id", "sec": "TFNDVAR01sec"})
    assert got == {
        "id": {"ak-12345": {"kubernetes_secret.modal.data.api-key"}},
        "sec": {"as-67890": {"kubernetes_secret.modal.data.api-key"}},
    }


def test_scan_skips_ambiguous_multi_sentinel_string():
    plan = {"resource_changes": [
        change("kubernetes_secret.modal",
               {"data": {"api-key": "a.b.c"}},
               {"data": {"api-key": "TFNDVAR00id.TFNDVAR01sec"}},
               type_="kubernetes_secret"),
    ]}
    assert scan(plan, {"id": "TFNDVAR00id", "sec": "TFNDVAR01sec"}) == {}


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


def test_random_bytes_round_trip():
    from terrafound.localvals import is_sentinel

    p = pending("random_bytes.sess", "random_bytes", {"length": 32})
    pr = _sentinel(p, 5)
    assert pr is not None and set(pr.forms) == {"base64", "hex"}
    assert is_sentinel("random_bytes", {"base64": pr.sentinel})
    raw = bytes(range(10, 42))
    want = base64.b64encode(raw).decode()
    assert _to_import_id(pr, "base64", want) == want
    assert _to_import_id(pr, "hex", raw.hex()) == want
    assert _to_import_id(pr, "hex", "abcd") is None


def test_is_sentinel_recognizes_every_probe_form():
    from terrafound.localvals import is_sentinel

    pw = _sentinel(pending("random_password.a", "random_password", {"length": 24}), 2)
    rid = _sentinel(pending("random_id.b", "random_id", {"byte_length": 16}), 3)
    uid = _sentinel(pending("random_uuid.c", "random_uuid", {}), 4)
    assert is_sentinel("random_password", {"result": pw.sentinel})
    assert is_sentinel("random_id", {"b64_url": rid.sentinel, "id": rid.sentinel})
    assert is_sentinel("random_uuid", {"result": uid.sentinel, "id": uid.sentinel})
    assert not is_sentinel("random_password", {"result": "hunter2hunter2hunter2"})
    assert not is_sentinel("random_id", {"b64_url": base64.urlsafe_b64encode(b"x" * 16).decode().rstrip("=")})
    assert not is_sentinel("aws_ssm_parameter", {"value": "TFND"})


def test_leftover_sentinels_are_dropped(tmp_path):
    import json

    from terrafound.localvals import drop_leftover_sentinels
    from terrafound.tf import Terraform

    tf = Terraform(root=tmp_path, workdir=tmp_path / "out", binary="python3")
    pw = _sentinel(pending("random_password.a", "random_password", {"length": 24}), 0)
    state = {"version": 4, "serial": 1, "lineage": "x", "resources": [
        {"mode": "managed", "type": "random_password", "name": "a", "instances": [{"attributes": {"result": pw.sentinel}}]},
        {"mode": "managed", "type": "random_password", "name": "b", "instances": [{"attributes": {"result": "realvalue"}}]},
    ]}
    tf.state_path.write_text(json.dumps(state))
    assert drop_leftover_sentinels(tf) == {"random_password.a"}
    assert tf.state_addresses() == {"random_password.b"}
