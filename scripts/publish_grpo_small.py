"""Publish completed pilot results only; optionally wait for the controller.

No training, allocation, credentials, or model weights are included in Git.
"""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
import fcntl
import json
from pathlib import Path
import subprocess
import time
import zipfile

from grpo_common import BASE,ROOT,checksum
from grpo_small_common import VERSION,save


def publish(aws200=False):
    version='grpo-aws200-v1' if aws200 else VERSION
    stem='grpo_aws200' if aws200 else 'grpo_small_v1'
    branch='grpo-aws-200' if aws200 else 'grpo-small-experiments'
    document='GRPO_AWS200_EXPERIMENTS.md' if aws200 else 'GRPO_SMALL_EXPERIMENTS.md'
    work=BASE/'results'/version
    progress=json.loads((BASE/(stem+'.status.json')).read_text())
    summary=json.loads((BASE/(stem+'.summary.json')).read_text())
    if progress['status']!='complete' or summary['status']!='complete':
        raise ValueError('Refusing to publish incomplete experiments as results')
    if summary['test_queries_used']!=0:raise ValueError('Unexpected test-set use')
    if subprocess.check_output(['git','branch','--show-current'],cwd=ROOT,text=True).strip()!=branch:
        raise ValueError('Publisher must run on its isolated experiment branch')
    if subprocess.check_output(['git','diff','--cached','--name-only'],cwd=ROOT,text=True).strip():
        raise ValueError('Unrelated staged changes require inspection')
    target=BASE/(stem+'_outputs.zip');part=target.with_suffix('.zip.part')
    downloaded=work/'downloaded'
    with zipfile.ZipFile(part,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(downloaded.rglob('*')):
            if path.is_file() and path.suffix in ('.json','.jsonl','.csv','.log'):
                archive.write(path,Path('run')/path.relative_to(downloaded))
        for name in ['source-bundle.zip','launch.json','aws-completion.json'] if aws200 else ['source-bundle.zip','controller.json']:
            archive.write(work/name,name)
        if aws200:
            archive.write(BASE/'grpo_aws200.attempts.json','prior-attempts.json')
            for name in ['vllm-sweep-launch.json','compatibility-ok.json','compatibility-kernel-build.json']:
                if (work/name).exists():archive.write(work/name,Path('compatibility')/name)
            for path in sorted((work/'vllm-sweep-downloaded/arms').glob('*/*.json')):
                if path.name in ['grpo_training.json','vllm-probe.json','rollout_benchmark.json','engine-config.json']:
                    archive.write(path,Path('compatibility')/path.relative_to(work/'vllm-sweep-downloaded'))
    if part.stat().st_size>45*1024**2:
        raise ValueError('Result archive too large for routine Git publication; inspect artifacts')
    with zipfile.ZipFile(part) as archive:
        if archive.testzip() is not None:raise ValueError('Result archive failed CRC check')
    part.replace(target)
    doc=BASE/document;body=doc.read_text()
    body=body.replace(next(line for line in body.splitlines() if line.startswith('Status:')),
        'Status: complete. The pilot used training and validation queries only; see the measured results below.')
    table=['\n## Measured results\n',
        '| Evaluation | Equivalent / 32 | Changed plans, equivalent | Fallback geometric speedup | Fallback total-time speedup |',
        '| --- | ---: | ---: | ---: | ---: |']
    for name,arm in summary['arms'].items():
        table.append(f"| {name} | {arm['equivalence_statuses'].get('equivalent',0)} | {arm['plan_changed_equivalent']} | {arm['copy_plan_neutral_fallback_geometric_mean']:.4f}× | {arm['copy_plan_neutral_fallback_total_ratio']:.4f}× |")
    if aws200:
        prior=Decimal(json.loads((BASE/'grpo_aws200.attempts.json').read_text())['training_compute_estimate_usd'])
        selected=Decimal(progress['training_compute_estimate_usd'])
        usage=(f'AWS training compute estimate: selected compatibility run and pilots ${selected:.4f}; '
               f'earlier attempts ${prior:.4f}; known total ${selected+prior:.4f}. '
               'Excludes storage, requests, transfer and other billed phases')
    else:usage='Compute units consumed: '+str(progress.get('compute_units_used','unknown'))
    table.extend(['',f"Completed {datetime.now(timezone.utc).isoformat()}. {usage}. Test queries used: 0.",
        '',f"Archive SHA-256: `{checksum(target)}`. The archive contains exact prompts, model responses, training logs, CPU checks, raw DuckDB profiles, source bundle, and provenance receipts. Adapter weights are retained locally under `benchmarks/results/{version}/` and are excluded from Git.",
        '', 'Ratios above use the documented original fallback for invalid/unverified outputs and neutralize copies and unchanged plans. Values below 1× mean slower overall. Inspect the CSV and JSON for raw paired timings, correctness failures, and training diagnostics. This single-seed pilot does not establish statistical significance or test-set gains.',''])
    if '\n## Measured results\n' in body:raise ValueError('Result documentation already exists; inspect before republishing')
    doc.write_text(body+'\n'.join(table))
    paths=[BASE/name for name in [stem+'.csv',stem+'.summary.json',stem+'_outputs.zip',document]]
    subprocess.run(['git','add','--',*(str(p.relative_to(ROOT)) for p in paths)],cwd=ROOT,check=True)
    subprocess.run(['git','commit','-m','Record completed small GRPO ablation results'],cwd=ROOT,check=True)
    subprocess.run(['git','push','origin',branch],cwd=ROOT,check=True)
    save(work/'publication.json',{'status':'pushed','commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),'archive_sha256':checksum(target)})


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--watch',action='store_true');args=parser.parse_args()
    work=BASE/'results'/VERSION;work.mkdir(parents=True,exist_ok=True)
    lock=(work/'publisher.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    deadline=time.monotonic()+24*3600
    while args.watch:
        progress=json.loads((BASE/'grpo_small_v1.status.json').read_text())
        if progress['status']=='complete':break
        if progress['status']=='needs_attention':raise RuntimeError('Controller needs attention; no complete-result publication')
        if time.monotonic()>deadline:raise TimeoutError('Stopped publication watcher after 24 hours')
        time.sleep(30)
    publish()


if __name__=='__main__':main()
