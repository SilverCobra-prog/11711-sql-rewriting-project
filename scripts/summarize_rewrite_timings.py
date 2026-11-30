"""Compute observed latency changes, with aggregate improvements limited to equal outputs."""
import argparse
from collections import Counter
import csv
from datetime import datetime,timezone
import hashlib
import io
import json
import math
from pathlib import Path
import statistics

ROOT=Path(__file__).resolve().parents[1]


def timing_row(row):
    record={k:row.get(k,'') for k in ('query_index','dataset','query_id','role','model_id','split',
        'rewrite_attempt','baseline_status','rewritten_status','baseline_execution_ms',
        'rewritten_execution_ms','equivalence_status','equivalence_reason','equivalence_method','equivalence_scope')}
    record.update(time_saved_ms='',time_reduction_percent='',speedup_baseline_over_rewrite='',
        correctness_qualified=False)
    if row['baseline_status']!='ok' or row['rewritten_status']!='ok':return record
    try:baseline=float(row['baseline_execution_ms']);rewrite=float(row['rewritten_execution_ms'])
    except (ValueError,TypeError,KeyError):return record
    if not all(math.isfinite(v) and v>0 for v in (baseline,rewrite)):return record
    record.update(time_saved_ms=baseline-rewrite,time_reduction_percent=100*(baseline-rewrite)/baseline,
        speedup_baseline_over_rewrite=baseline/rewrite,
        correctness_qualified=row['equivalence_status']=='equivalent')
    return record


def summarize(rows):
    qualified=[r for r in rows if r['correctness_qualified']]
    summary={'queries':len(rows),'equivalence_statuses':dict(Counter(r['equivalence_status'] for r in rows)),
        'correctness_qualified_queries':len(qualified),'faster_equivalent':0,'slower_equivalent':0,
        'equal_time_equivalent':0}
    if qualified:
        ratios=[r['speedup_baseline_over_rewrite'] for r in qualified]
        baseline=sum(float(r['baseline_execution_ms']) for r in qualified)
        rewrite=sum(float(r['rewritten_execution_ms']) for r in qualified)
        summary.update(faster_equivalent=sum(r>1 for r in ratios),slower_equivalent=sum(r<1 for r in ratios),
            equal_time_equivalent=sum(r==1 for r in ratios),
            baseline_total_ms=baseline,rewritten_total_ms=rewrite,time_saved_total_ms=baseline-rewrite,
            total_time_reduction_percent=100*(baseline-rewrite)/baseline,
            ratio_of_total_times=baseline/rewrite,median_speedup=statistics.median(ratios),
            geometric_mean_speedup=math.exp(statistics.mean(math.log(r) for r in ratios)))
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,default=ROOT/'benchmarks/ministral_14b_combined.csv')
    parser.add_argument('--output',type=Path,default=ROOT/'benchmarks/ministral_14b_timing_comparison.csv')
    args=parser.parse_args();csv.field_size_limit(2**31-1)
    source=args.input.read_bytes();records=[timing_row(row) for row in csv.DictReader(io.StringIO(source.decode(),newline=''))]
    if not records:raise ValueError('No input records')
    args.output.parent.mkdir(parents=True,exist_ok=True);temporary=args.output.with_suffix('.csv.part')
    with temporary.open('w',newline='') as target:
        writer=csv.DictWriter(target,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    temporary.replace(args.output)
    summary={**summarize(records),'updated_utc':datetime.now(timezone.utc).isoformat(),
        'source_csv':str(args.input),'source_sha256':hashlib.sha256(source).hexdigest(),
        'csv_sha256':hashlib.sha256(args.output.read_bytes()).hexdigest(),
        'formulas':{'time_saved_ms':'baseline_ms - rewrite_ms','time_reduction_percent':'100 * (baseline_ms - rewrite_ms) / baseline_ms',
                    'speedup_baseline_over_rewrite':'baseline_ms / rewrite_ms'},
        'scope':'Observed single-sample timings. Aggregates include only successful executions verified equivalent by the recorded method (loaded-data output comparison or identical SQL semantics). Unverified checks may still be pending; not a repeated paired performance trial.'}
    temporary=args.output.with_suffix('.summary.json.part');temporary.write_text(json.dumps(summary,indent=2)+'\n')
    temporary.replace(args.output.with_suffix('.summary.json'))
    print(json.dumps(summary,indent=2))
    return 0


if __name__=='__main__':raise SystemExit(main())
