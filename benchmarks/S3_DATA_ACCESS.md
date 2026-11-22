# Download the shared benchmark databases

The database files are stored in a private S3 bucket in **us-east-2 (Ohio)**:

- [Open the bucket in the AWS console](https://s3.console.aws.amazon.com/s3/buckets/sql-rewriting-data-617847241307-use2-20261122?region=us-east-2&tab=objects)
- Dataset location: `s3://sql-rewriting-data-617847241307-use2-20261122/datasets/v1/`

**Current external-sharing restriction:** the bucket policy grants account
`869843198886` read access, but the owner's organization RCP explicitly denies
S3 requests from outside the organization. External downloads remain blocked
until an appropriate organization-policy exception is approved and applied.
See [the confirmed diagnosis](S3_ACCESS_INVESTIGATION.md).

## Get access first

Ask the repository owner to grant your AWS identity read access. Provide your
AWS account ID and the IAM role or user ARN you use. A GitHub invitation or
this document's link does not grant S3 access. The owner can add collaborators
later; the bucket remains private and does not require public access.

The download commands need `s3:ListBucket` for the `datasets/v1/` prefix and
`s3:GetObject` for objects under that prefix. Cross-account users also need their
own identity permissions and a bucket policy granting the specified identity
access. Bucket-owner-enforced ownership disables ACLs: do not use object ACLs
to share these files.

## Download into your repository clone

Install AWS CLI v2 and sign in with the AWS profile granted access. For example,
if your organization uses IAM Identity Center:

```sh
aws sso login --profile YOUR_PROFILE
aws sts get-caller-identity --profile YOUR_PROFILE
```

Use your organization's normal sign-in method if it does not use Identity
Center. Check that the printed account/ARN matches the identity granted access.
Do not put AWS credentials in this repository.

From the **repository root**, download the databases:

```sh
aws s3 sync \
  s3://sql-rewriting-data-617847241307-use2-20261122/datasets/v1/benchmarks/ \
  ./benchmarks/ \
  --region us-east-2 --profile YOUR_PROFILE
```

This restores paths such as `benchmarks/job/data/job.duckdb`. It does not delete
local files. Omit `--profile YOUR_PROFILE` if your authorized credentials use
the default profile. Storage and download requests/data transfer can incur
[S3 charges](https://aws.amazon.com/s3/pricing/).

## Verify files and restore dataset aliases

The committed `shared_data.manifest.json` records the file paths, byte counts,
SHA-256 checksums and relative directory symlinks. After downloading, run this
from the repository root:

```sh
python3 scripts/verify_shared_databases.py
```

The verifier checks every database and recreates missing shared-data directory
aliases, such as SQLStorm's link to the JOB database. It refuses to replace
existing conflicting files or directories. Symlink creation requires operating
system support and appropriate permissions.

## What is included

This snapshot contains the local `.duckdb` database files for DSB, JOB,
TPC-H, TPC-DS, SQLStorm, Effi-SQL and the external DuckDB database fixtures.
MusicBrainz is excluded. Some benchmarks share database files through aliases.
Source archives, model weights, raw model responses and non-database fixtures
are not uploaded in this snapshot. Query SQL and the frozen dataset splits
remain in Git. Workloads requiring additional CSV/JSON/upstream fixtures still
need the repository's existing data-preparation steps; downloading these
database files alone does not provision every external fixture.

## Troubleshooting

- `AccessDenied`: check your signed-in account/role and ask the owner to verify
  read permissions. A sign-in refresh cannot override an organization policy deny.
- An empty bucket view: open the `datasets/v1/` prefix and confirm the region is
  `us-east-2`.
- Missing or mismatched files: rerun the download and verification. Do not
  benchmark a corrupted or partly downloaded database.

The bucket link is permanent. Direct AWS access continues while your permissions
remain granted; no expiring download link or shared AWS password is needed.
