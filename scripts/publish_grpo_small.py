"""Publish completed pilot results only; optionally wait for the controller.

No training, allocation, credentials, or model weights are included in Git.
"""
import argparse
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import subprocess
import time
import zipfile

from grpo_common import BASE,ROOT,checksum
from grpo_small_common import VERSION,save


def publish():
    work=BASE/'results'/VERSION
    progress=json.loads((BASE/'grpo_small_v1.status.json').read_text())
    summary=json.loads((BASE/'grpo_small_v1.summary.json').read_text())
    if progress['status']!='complete' or summary['status']!='complete':
        raise ValueError('Refusing to publish incomplete experiments as results')
    if summary['test_queries_used']!=0:raise ValueError('Unexpected test-set use')
    if subprocess.check_output(['git','branch','--show-current'],cwd=ROOT,text=True).strip()!='grpo-small-experiments':
        raise ValueError('Publisher must run on its isolated experiment branch')
    if subprocess.check_output(['git','diff','--cached','--name-only'],cwd=ROOT,text=True).strip():
        raise ValueError('Unrelated staged changes require inspection')
    target=BASE/'grpo_small_v1_outputs.zip';part=target.with_suffix('.zip.part')
    downloaded=work/'downloaded'
    with zipfile.ZipFile(part,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(downloaded.rglob('*')):
            if path.is_file() and path.suffix in ('.json','.jsonl','.csv','.log'):
                archive.write(path,Path('run')/path.relative_to(downloaded))
        for name in ['source-bundle.zip','controller.json']:
            archive.write(work/name,name)
    if part.stat().st_size>45*1024**2:
        raise ValueError('Result archive too large for routine Git publication; inspect artifacts')
    with zipfile.ZipFile(part) as archive:
        if archive.testzip() is not None:raise ValueError('Result archive failed CRC check')
    part.replace(target)
    doc=BASE/'GRPO_SMALL_EXPERIMENTS.md';body=doc.read_text()
    body=body.replace(next(line for line in body.splitlines() if line.startswith('Status:')),
        'Status: complete. The pilot used training and validation queries only; see the measured results below.')
    table=['\n## Measured results\n',
        '| Evaluation | Equivalent / 32 | Changed plans, equivalent | Fallback geometric speedup | Fallback total-time speedup |',
        '| --- | ---: | ---: | ---: | ---: |']
    for name,arm in summary['arms'].items():
        table.append(f"| {name} | {arm['equivalence_statuses'].get('equivalent',0)} | {arm['plan_changed_equivalent']} | {arm['copy_plan_neutral_fallback_geometric_mean']:.4f}× | {arm['copy_plan_neutral_fallback_total_ratio']:.4f}× |")
    table.extend(['',f"Completed {datetime.now(timezone.utc).isoformat()}. Compute units consumed: {progress.get('compute_units_used','unknown')}. Test queries used: 0.",
        '',f"Archive SHA-256: `{checksum(target)}`. The archive contains exact prompts, model responses, training logs, CPU checks, raw DuckDB profiles, source bundle, and provenance receipts. Adapter weights are retained locally in `benchmarks/results/{VERSION}/*-adapter.zip` and are excluded from Git.",
        '', 'Ratios above use the documented original fallback for invalid/unverified outputs and neutralize copies and unchanged plans. Values below 1× mean slower overall. Inspect the CSV and JSON for raw paired timings, correctness failures, and training diagnostics. This single-seed pilot does not establish statistical significance or test-set gains.',''])
    if '\n## Measured results\n' in body:raise ValueError('Result documentation already exists; inspect before republishing')
    doc.write_text(body+'\n'.join(table))
    paths=[BASE/name for name in ['grpo_small_v1.csv','grpo_small_v1.summary.json','grpo_small_v1_outputs.zip','GRPO_SMALL_EXPERIMENTS.md']]
    subprocess.run(['git','add','--',*(str(p.relative_to(ROOT)) for p in paths)],cwd=ROOT,check=True)
    subprocess.run(['git','commit','-m','Record completed small GRPO ablation results'],cwd=ROOT,check=True)
    subprocess.run(['git','push','origin','grpo-small-experiments'],cwd=ROOT,check=True)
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
