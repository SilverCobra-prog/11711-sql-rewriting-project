#!/usr/bin/env python3
"""Keep the retest export current and stop redundant work once every case finishes."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--parent-pid',type=int,required=True)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    checkpoints=[root/'benchmarks/results'/name/'checkpoint.jsonl'
                 for name in ('error-retest-409','error-retest-409-tail')]
    previous=None
    while True:
        sizes=tuple(p.stat().st_size for p in checkpoints)
        if sizes!=previous:
            exported=subprocess.run([sys.executable,'scripts/report_error_retest.py'],cwd=root,
                                    capture_output=True,text=True)
            if exported.returncode:
                print(exported.stderr,flush=True)
                time.sleep(5)
                continue
            previous=sizes
            summary=json.loads((root/'benchmarks/error_retest_409.summary.json').read_text())
            print(f"{summary['completed']}/409: {summary['status']}",flush=True)
            if summary['completed']==409:
                # The second run already covered the tail. Once the primary's
                # long case finishes, subsequent primary cases are duplicates.
                command=subprocess.run(['ps','-p',str(args.parent_pid),'-o','command='],
                                       capture_output=True,text=True).stdout
                expected='scripts/execute_all_queries.py --query-indices benchmarks/error_retest_409.indices.json'
                if expected in command:
                    processes=subprocess.check_output(['ps','-A','-o','pid=,ppid='],text=True)
                    children=[int(line.split()[0]) for line in processes.splitlines()
                              if int(line.split()[1])==args.parent_pid]
                    for pid in children+[args.parent_pid]:
                        try:os.kill(pid,signal.SIGTERM)
                        except ProcessLookupError:pass
                    print('Stopped redundant follow-on executions after all 409 cases completed.',flush=True)
                return
        time.sleep(5)


if __name__=='__main__':main()
