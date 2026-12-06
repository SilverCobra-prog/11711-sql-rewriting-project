# RL checkpoint archive on S3

The selected final model is **checkpoint 185**, covering **740 training queries**.
See [RL_CHECKPOINT_185.md](RL_CHECKPOINT_185.md) for training and split provenance.

- AWS account: `617847241307` (now the default local AWS CLI account).
- Region: `us-east-2`.
- Bucket: `sql-rewriting-data-617847241307-use2-20261122`.
- Archive prefix: `archives/ministral-rl-checkpoint185-20261206/`.
- [Open the archive in the AWS console](https://s3.console.aws.amazon.com/s3/buckets/sql-rewriting-data-617847241307-use2-20261122?region=us-east-2&prefix=archives%2Fministral-rl-checkpoint185-20261206%2F&showversions=false).

## Collaborator access

The archive grants `s3:ListBucket` (scoped to this archive prefix) and
`s3:GetObject` to AWS account **869843198886**, matching the existing
`datasets/v1/` collaborator grant. The policy was validated with IAM Access
Analyzer (no findings), applied, and read back to verify it. S3 reports that the
bucket policy is not public. Existing dataset permissions remain unchanged.

## Saved checkpoints

Each checkpoint directory contains the LoRA adapter weights/configuration,
optimizer, scheduler, trainer and RNG states, tokenizer files, exact query ledger,
and the local download/checksum receipt.

| Completed queries | Optimizer step | S3 directory relative to the archive prefix |
| ---: | ---: | --- |
| 200 | 50 | `checkpoints/queries-000200/` |
| 400 | 100 | `checkpoints/queries-000400/` |
| 600 | 150 | `checkpoints/queries-000600/` |
| **740 (final)** | **185** | `checkpoints/queries-000740/` |

Checkpoint 0 was not saved as a separate RL adapter. Its effective policy is the
pinned BF16 base model with a zero-delta initial LoRA adapter. The exact base
revision and initialization parameters are in `manifests/initial-policy.json`.
**The full base-model weights are not included in this upload**; retrieve the
pinned revision specified there from Hugging Face when needed.

## Scope and verification

The RL checkpoint upload contains **96 checkpoint and manifest files**, plus
`upload-manifest.json`. The manifest records every S3 key, byte count and SHA-256.
The upload script validates local hashes against the checkpoint download receipts,
uses S3 upload checksums and AES256 server-side encryption, and checks each
uploaded object's byte length and recorded SHA-256 metadata.

Only checkpoints and manifests were selected for S3 by the user. **Raw logs,
database fixtures, model caches and unrelated Modal volumes are excluded.**
Dataset v8's split summary, partition index lists and checkpoint cutoff record are
under `manifests/dataset-v8/`. SQL query files remain in the GitHub v8 split.

Local upload receipts are in:

`benchmarks/results/ministral-base-iterative-grpo-golden-v3-downloaded/s3_upload_status.json`

The idempotent upload/verification helper is
[scripts/upload_rl_checkpoints_s3.py](scripts/upload_rl_checkpoints_s3.py).

## Retrieve the final adapter and resume state

```sh
aws s3 sync \
  s3://sql-rewriting-data-617847241307-use2-20261122/archives/ministral-rl-checkpoint185-20261206/checkpoints/queries-000740/ \
  ./checkpoint-185-archive/ \
  --region us-east-2
```

The adapter is inside `./checkpoint-185-archive/checkpoint/`. Use it with the pinned
base revision; it is not a standalone full model. Training is intentionally frozen
at update 185. Do not resume training on the 35 queries moved to v8 ID test.

## SFT adapters

The two existing SFT adapters are also stored under this same shared archive prefix:

| Adapter | Actual training pairs | Optimizer steps | S3 directory relative to the archive prefix |
| --- | ---: | ---: | --- |
| SFT150 | 150 | 57 | `sft-adapters/sft150/` |
| SFTall (referred to as “300”) | **244 verified pairs out of 300** | 93 | `sft-adapters/sftall/` |

Each includes `adapter/adapter_model.safetensors`, `adapter/adapter_config.json`,
`adapter/README.md`, and `training_receipt.json`. Their weights/configuration
SHA-256 hashes match the adapters previously used for the recorded SFT validation
runs. `sft-adapters/upload-manifest.json` records the uploaded objects, hashes,
training counts and pinned base revision. The existing archive collaborator grant
also covers these SFT adapters. These are separate from the base-start RL adapter
selected at checkpoint 185.
