# Confirmed cause of the cross-account S3 denial

## Resolution reported by the user

The user disabled RCPs and confirmed that recipient access then worked. A
management-account `ListRoots` check afterward showed only the SCP policy type
enabled; RCPs were not enabled. S3 still classified the bucket as non-public.
The assistant did not disable RCPs or apply its proposed scoped exception.
The disabled policy type affects organization-wide RCP protections, rather than
only this dataset bucket. The following sections preserve the original diagnosis.

## Finding

The bucket owner's organization has an inherited resource control policy that
blocks external S3 access. The bucket's read-only grant to account `869843198886`
cannot override that explicit deny. This identifies a concrete blocker on the
bucket owner's side; resolving it still requires a recipient-side download test
to establish that no additional restriction exists.

- Bucket: `sql-rewriting-data-617847241307-use2-20261122`, `us-east-2`.
- Bucket-owning account: `617847241307`.
- Recipient: `arn:aws:iam::869843198886:root`.
- Organization: `o-920lh5yvyb`; management account: `177258422215`.
- Attachment point: organization root `r-3s9s`, inherited by the owning account.
- Blocking RCP: **`p-02ri53k7nc`**, **`ManagedAccountResourceControlPolicy`**.
- Blocking statement: **`DenyAnyoneOutsideMyOrgAndAWS`**.

The statement denies multiple service families, including `s3:*`, on all
resources when `aws:PrincipalOrgID` differs from `${aws:ResourceOrgID}` (or is
absent), the principal ARN exists, and the principal is not an AWS service.
The recipient's authenticated root identity satisfies these conditions.
Management-account `ListAccounts` confirmed that recipient account
`869843198886` is not in this organization.

## Evidence and checks

1. The recipient reported `ListObjectsV2: AccessDenied` and `HeadObject: 403
   Forbidden`, including from CloudShell. Their STS identity output identifies
   account `869843198886` and its root identity.
2. The live bucket policy grants that exact account `s3:ListBucket` and
   `s3:GetBucketLocation`, and grants `s3:GetObject` on `datasets/v1/*` over TLS.
3. The owner can list and read the existing manifest. It uses SSE-S3 (`AES256`),
   not KMS encryption that would require another key permission.
4. Requester Pays is off, ownership is bucket-owner-enforced, and S3 classifies
   the bucket policy as non-public. There is no account-level public-access-block
   configuration; the bucket's public-access blocks remain enabled.
5. IAM Access Analyzer `ValidatePolicy` returned no findings for the sharing
   resource policy. This is static validation, not a successful recipient request.
6. Both original CLI profiles (`default`, `anlp`) reached the member account and
   lacked organization-policy read permissions. A read-only attempt to assume
   the management role was denied.
7. After the user authorized the browser sign-in, a separate `org-management`
   CLI profile reached management account `177258422215`. The investigation read
   SCPs/RCPs attached to the owning account and every ancestor through the root,
   including each policy document. This exposed the RCP deny above.
8. No CloudTrail trails, CloudTrail Lake event data stores, or Access Analyzer
   analyzers were found in `us-east-2`; bucket access logging was not enabled.
   The diagnosis is based on the policy and identity evidence, not a captured
   recipient-side authorization trace.

The full policy-read receipt is stored locally in the ignored directory:
`benchmarks/results/shared-data-upload/organization-policy-investigation.json`.
No credentials or browser authorization codes are stored in this document.

## Required change

An organization administrator needs to review a narrowly scoped exception for
the recipient account's read-only access to this bucket and dataset prefix.
Do not remove the organization-wide guardrail or simply exempt the recipient
from every protected service/resource. Another Allow statement cannot override
the existing explicit Deny.

**No SCP or RCP was changed during this investigation.** The bucket remains
private. Once the relevant exception is applied, repeat the recipient's listing
and manifest-download tests before claiming that access works.

AWS documents how [RCPs restrict external principals accessing member-account
resources](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_rcps.html)
and how [organization policies can cause S3 access-denied
errors](https://docs.aws.amazon.com/AmazonS3/latest/userguide/troubleshoot-403-errors.html).
