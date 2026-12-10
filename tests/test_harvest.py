from terrafound.harvest import parse_log


def ids(text):
    return {a: h.id for a, h in parse_log(text, "log.txt").items()}


def test_refreshing_and_creation_lines():
    log = """
aws_vpc.main: Refreshing state... [id=vpc-123]
aws_sqs_queue.jobs: Creation complete after 26s [id=https://sqs.us-east-1.amazonaws.com/123456789012/jobs]
data.aws_caller_identity.me: Read complete after 0s [id=123456789012]
"""
    assert ids(log) == {
        "aws_vpc.main": "vpc-123",
        "aws_sqs_queue.jobs": "https://sqs.us-east-1.amazonaws.com/123456789012/jobs",
    }


def test_ansi_codes_are_stripped():
    log = "\x1b[0m\x1b[1maws_vpc.main: Refreshing state... [id=vpc-123]\x1b[0m\n"
    assert ids(log) == {"aws_vpc.main": "vpc-123"}


def test_github_actions_timestamp_prefix():
    log = (
        "2026-12-01T10:00:00.1234567Z \x1b[0m\x1b[1maws_kms_key.data: Refreshing state... [id=1234abcd]\x1b[0m\n"
        "2026-12-01T10:00:01.0000000Z aws_s3_bucket.logs: Refreshing state... [id=my-logs]\n"
    )
    assert ids(log) == {"aws_kms_key.data": "1234abcd", "aws_s3_bucket.logs": "my-logs"}


def test_module_and_for_each_addresses():
    log = """
module.app["x"].aws_iam_role.this: Refreshing state... [id=app-x]
module.net.module.sub[0].aws_subnet.private["us-west-2a"]: Refreshing state... [id=subnet-1]
"""
    assert ids(log) == {
        'module.app["x"].aws_iam_role.this': "app-x",
        'module.net.module.sub[0].aws_subnet.private["us-west-2a"]': "subnet-1",
    }


def test_later_lines_win_and_destroy_removes():
    log = """
aws_instance.a: Refreshing state... [id=i-old]
aws_instance.a: Creation complete after 30s [id=i-new]
aws_instance.b: Refreshing state... [id=i-b]
aws_instance.b: Destroying... [id=i-b]
aws_instance.b: Destruction complete after 40s
"""
    assert ids(log) == {"aws_instance.a": "i-new"}


def test_synthetic_state_ids_are_skipped_but_import_ids_kept():
    log = """
aws_iam_role_policy_attachment.read: Refreshing state... [id=app-20261210215747833800000003]
aws_route_table_association.a: Importing from ID "subnet-1/rtb-1"...
aws_security_group_rule.https: Preparing import... [id=sg-1_ingress_tcp_443_443_10.0.0.0/8]
"""
    got = parse_log(log, "log.txt")
    assert "aws_iam_role_policy_attachment.read" not in got
    assert got["aws_route_table_association.a"].id == "subnet-1/rtb-1"
    assert got["aws_route_table_association.a"].exact
    assert got["aws_security_group_rule.https"].id == "sg-1_ingress_tcp_443_443_10.0.0.0/8"
    assert got["aws_security_group_rule.https"].exact


def test_source_records_line_number():
    got = parse_log("\n\naws_vpc.main: Refreshing state... [id=vpc-1]\n", "ci.txt")
    assert got["aws_vpc.main"].source == "log:ci.txt:3"
    assert not got["aws_vpc.main"].exact


def test_cli_import_line_with_escaped_quote():
    assert ids('aws_ssm_parameter.p: Importing from ID "/a\\"b"...\n') == {"aws_ssm_parameter.p": '/a"b'}
