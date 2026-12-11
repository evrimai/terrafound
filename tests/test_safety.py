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


def test_lock_file_created_by_init_is_moved_out_of_the_root(tmp_path):
    tf = Terraform(root=tmp_path, workdir=tmp_path / "out", binary="python3")
    (tmp_path / ".terraform.lock.hcl").write_text("# from init\n")
    tf.cleanup()
    assert not (tmp_path / ".terraform.lock.hcl").exists()
    assert (tmp_path / "out" / ".terraform.lock.hcl").read_text() == "# from init\n"


def test_existing_lock_file_is_left_alone(tmp_path):
    (tmp_path / ".terraform.lock.hcl").write_text("# user's\n")
    tf = Terraform(root=tmp_path, workdir=tmp_path / "out", binary="python3")
    tf.cleanup()
    assert (tmp_path / ".terraform.lock.hcl").read_text() == "# user's\n"
