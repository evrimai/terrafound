import json

import pytest

from terrafound.cli import main
from terrafound.tf import Terraform


def test_cleanup_keeps_a_users_own_override(tmp_path):
    tf = Terraform(root=tmp_path, workdir=tmp_path / "out", binary="python3")
    tf.override_path.write_text('terraform {\n  backend "s3" {}\n}\n')
    with pytest.raises(SystemExit):
        tf.install_override()
    tf.cleanup()
    assert tf.override_path.exists()
    tf.override_path.unlink()
    tf.install_override()
    tf.cleanup()
    assert not tf.override_path.exists()


def state(result):
    return {"version": 4, "serial": 1, "lineage": "x", "resources": [
        {"mode": "managed", "type": "random_password", "name": "a", "instances": [{"attributes": {"result": result}}]}]}


def test_push_refuses_probe_values(tmp_path):
    p = tmp_path / "s.tfstate"
    p.write_text(json.dumps(state("TFND000ZqZqZqZqZqZqZqZqZ")))
    with pytest.raises(SystemExit, match="probe values"):
        main(["push", str(p), "s3://b/k"])


def test_push_allows_tfnd_inside_real_values(tmp_path, monkeypatch):
    p = tmp_path / "s.tfstate"
    p.write_text(json.dumps(state("abcTFNDxyz")))

    class Stop(Exception):
        pass

    def fake_aws(*a, **kw):
        raise Stop

    monkeypatch.setattr("terrafound.aws.Aws", fake_aws)
    with pytest.raises(Stop):
        main(["push", str(p), "s3://b/k"])
