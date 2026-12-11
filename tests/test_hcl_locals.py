from terrafound.hcl_locals import locals_index, module_locals
from terrafound.plan import PlanIndex

TF = r'''
# locals { fake = aws_iam_role.commented }
locals {
  user_data = <<-EOT
    #!/bin/bash
    echo "${tls_private_key.host.public_key_openssh}" >> /root/.ssh/authorized_keys
  EOT
  name   = "${var.env}-app"   // trailing comment with aws_s3_bucket.nope
  tags   = merge(local.base, { Name = local.name })
  base   = { team = "x" }
  nested = {
    a = { b = module.net.vpc_id }
  }
  url = "https://example.com/#anchor"
}

resource "aws_instance" "web" {
  user_data = local.user_data
}
'''


def test_module_locals(tmp_path):
    (tmp_path / "main.tf").write_text(TF)
    got = module_locals(tmp_path)
    assert got["user_data"] == {"tls_private_key.host"}
    assert got["name"] == {"var.env"}
    assert got["tags"] == {"local.base", "local.name"}
    assert got["nested"] == {"module.net"}
    assert got["url"] == set()
    assert "fake" not in got


def test_consumers_follow_locals(tmp_path):
    (tmp_path / "main.tf").write_text(TF)
    raw = {"configuration": {"root_module": {"resources": [
        {"address": "aws_instance.web", "mode": "managed", "type": "aws_instance", "name": "web",
         "expressions": {"user_data": {"references": ["local.user_data"]}}},
        {"address": "tls_private_key.host", "mode": "managed", "type": "tls_private_key", "name": "host",
         "expressions": {}},
    ]}}}
    assert PlanIndex.load(raw).consumers_of("tls_private_key.host") == set()
    idx = PlanIndex.load(raw, locals_=locals_index(tmp_path, tmp_path / "missing"))
    assert idx.consumers_of("tls_private_key.host") == {"aws_instance.web"}


def test_module_dirs_from_modules_json(tmp_path):
    (tmp_path / "modules" / "app").mkdir(parents=True)
    (tmp_path / "modules" / "app" / "main.tf").write_text("locals {\n  x = aws_iam_role.this.arn\n}\n")
    (tmp_path / "data" / "modules").mkdir(parents=True)
    (tmp_path / "data" / "modules" / "modules.json").write_text(
        '{"Modules":[{"Key":"","Dir":"."},{"Key":"app","Dir":"modules/app"}]}')
    got = locals_index(tmp_path, tmp_path / "data")
    assert got["module.app."] == {"x": {"aws_iam_role.this"}}
