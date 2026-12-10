# terrafound

Rebuild lost Terraform or OpenTofu state from your code and your cloud account.

If your state is gone (deleted bucket, corrupted file, or a backend like HCP Terraform that you
can't reach), your infrastructure is still running and your `.tf` code still describes it. What's
missing is the map between the two: which real object each resource address points to. terrafound
rebuilds that map, imports everything into a fresh state file, and tells you exactly what the
resulting plan would still change.

```sh
uvx terrafound rebuild ./infra/prod --var-file prod.tfvars --from old-ci-logs/*.txt
```

## How it works

1. **Enumerate.** Plan the configuration against an empty local state. Every resource shows up
   as "to create", with `count`, `for_each` and modules expanded and every known argument value.
2. **Resolve an import ID for each address**, from the cheapest and most exact source to the
   least:
   - `--ids`: pairs you supply by hand.
   - `--from`: old plan/apply logs (every `Refreshing state... [id=...]` line), old state files,
     and `terraform show -json` plan files. CI logs from GitHub Actions, GitLab or Atlantis usually
     cover everything.
   - Rules: about 90 resource types whose import ID follows from config (bucket names, role
     names, `role/policy_arn`, Route 53 record IDs, and so on).
   - Read-only lookups: AWS Describe/List APIs and the tagging API (VPC by CIDR and tags, subnet by
     VPC and CIDR, security group by name, ACM certificate by domain, CloudFront by aliases, KMS key
     through its alias, ...), plus Datadog and Vercel.
3. **Import without touching infrastructure.** Resolved IDs go into `import {}` blocks and one
   targeted plan. terrafound applies that plan only if every change in it is a no-op import.
   Anything else (an import that would also update, or a dependency that would be created) falls
   back to `terraform import`, which only writes state.
4. **Repeat.** Imported parents make their children's IDs known (a subnet's `vpc_id`, a policy
   attachment's `policy_arn`), so the next round resolves more.
5. **Recover local-only values.** `random_password`, `random_id` and friends have no remote
   object, and importing them wrong rotates whatever uses them. terrafound imports each with a
   sentinel value, plans, and reads the real value from the consumer's live value at the
   sentinel's position (an SSM parameter, a secret, a connection string). Missing required
   variables get the same treatment, so workspace variables that only lived in HCP Terraform
   come back too.
6. **Verify.** A final full plan, summarized in `report.md`: what would still be created,
   updated or replaced, and why.

The state is written to a local scratch file (`terrafound-out/<dir>/terraform.tfstate`). Your
configuration's backend is overridden only for the run, through a temporary
`terrafound_override.tf` that's removed on exit.

## Safety

- Needs only read access to your cloud. `plan`, `import` and the lookups are all read-only.
- Never applies anything except a saved plan it has checked is entirely no-op imports.
- Never edits your `.tf` files.
- `terrafound push` refuses to overwrite an existing S3 object.
- The rebuilt state, `recovered.tfvars.json` and the output directory contain secrets. Treat them
  like your old state.

## Moving to S3

```sh
terrafound push terrafound-out/prod/terraform.tfstate s3://my-tf-state/prod/terraform.tfstate
```

This prints a backend block:

```hcl
terraform {
  backend "s3" {
    bucket       = "my-tf-state"
    key          = "prod/terraform.tfstate"
    region       = "us-west-2"
    encrypt      = true
    use_lockfile = true
  }
}
```

Replace your `cloud {}` or `backend "remote"` block with it, run `terraform init -reconfigure`,
then `terraform plan` and check it matches the report before you apply anything.

## Using it with an agent

`skills/terrafound/SKILL.md` is an agent skill (Claude Code, Codex, Cursor, Indent and others
that read `SKILL.md`). terrafound handles the bulk; the agent handles the tail: choosing between
ambiguous candidates, finding IDs for unusual resource types, and explaining what each remaining
plan change means. Copy the folder into your agent's skills directory.

## Options

```
terrafound rebuild DIR
  --tf terraform|tofu     binary to run (default terraform)
  --var-file F / --var k=v
  --from FILE             logs, old state files, or plan JSON to harvest IDs from (repeatable)
  --ids FILE              manual `address id` lines or a JSON object (highest priority)
  --profile P --region R  AWS profile and default region for lookups and for terraform
  --dry-run               resolve one round and write imports.tf without importing
  --out DIR               output directory (default ./terrafound-out/<dir>)

terrafound harvest FILE...   print address -> ID pairs found in logs/state/plans
terrafound push STATE s3://bucket/key [--force] [--kms-key-id K]
```

Rerunning `rebuild` with the same `--out` resumes from the state already written.

## Limits

- The configuration has to plan. If `count`/`for_each` depends on values only known after apply,
  plan fails on empty state; supply those resources' IDs with `--ids` via a partial config, or
  temporarily hardcode the keys.
- `tls_private_key` and other local-only resources with no import support are regenerated.
- Write-only arguments (RDS `master_password`, ElastiCache `auth_token`) can't be read back, so
  the plan shows them as updates. Applying those rotates the credential.
- AWS lookups cover the common types. Other providers get rules and log harvesting, and the
  agent skill covers the rest.

## Development

```sh
uv venv && uv pip install -e '.[test]'
tests/e2e/run.sh terraform   # applies a fixture against moto, deletes state, rebuilds, checks
tests/e2e/run.sh tofu
```

Apache-2.0.
