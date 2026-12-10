from terrafound.commit import _short_error

FOR_EACH = """
Error: Invalid for_each argument

  on modules/ecr-repos/main.tf line 49, in resource "aws_ecr_lifecycle_policy" "main":
  49:   for_each = length(local.lifecycle_rules) > 0 ? aws_ecr_repository.main : {}
"""


def test_config_error_points_at_default_mode():
    msg = _short_error(FOR_EACH)
    assert msg.startswith("Invalid for_each argument at modules/ecr-repos/main.tf:49")
    assert "without --import-only" in msg


def test_other_errors_are_kept_short():
    assert _short_error("Error: Cannot import non-existent remote object\n\nWhile attempting...") == \
        "Cannot import non-existent remote object"
