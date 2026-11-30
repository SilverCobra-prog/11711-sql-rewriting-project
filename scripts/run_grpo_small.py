"""Run one bounded Colab GPU pilot, back up outputs, release GPU, then grade on CPU.

Usage: uvx --from google-colab-cli python scripts/run_grpo_small.py
Allocation failures rotate A100 -> L4 -> H100. Paid execution failures stop for
inspection; no credit purchases or AWS resources are created.
"""
import base64
from datetime import datetime, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import zipfile
from urllib.parse import quote

from grpo_common import ROOT, BASE, file_bytes
from grpo_small_common import VERSION, ARMS, save, load_frozen
import run_colab_grpo as legacy

WORK = BASE / 'results' / VERSION
PUBLIC = BASE / 'grpo_small_v1.status.json'
CLI = ['uvx','--from','google-colab-cli','python',str(ROOT/'scripts/colab_proxy_cli.py'),'--auth','oauth2']
MAX_UNITS=40
MAX_SECONDS=4*3600


def now():return datetime.now(timezone.utc).isoformat()


def status(**fields):
    old=json.loads(PUBLIC.read_text()) if PUBLIC.exists() else {}
    value={**old,**fields,'updated_utc':now()}
    save(PUBLIC,value)
    mirror=WORK.resolve().parents[1]/PUBLIC.name
    if mirror!=PUBLIC:save(mirror,value)


def balance():
    result=subprocess.run(CLI+['usage'],capture_output=True,text=True,timeout=120)
    if result.returncode:raise RuntimeError('Cannot verify Colab compute credit budget')
    text=result.stdout+result.stderr
    b=re.search(r'Current balance:\s*([\d.]+)',text)
    rate=re.search(r'Usage rate:\s*([\d.]+)',text)
    if not b:raise RuntimeError('Unrecognized Colab usage response')
    return float(b[1]),float(rate[1]) if rate else 0.0


def bundle():
    load_frozen(BASE/'grpo/small-v1')
    scripts=['grpo_small_suite.py','grpo_small_common.py']
    original=legacy.SCRIPTS
    legacy.SCRIPTS=tuple(dict.fromkeys([*original,*scripts]))
    try:raw,_=legacy.bundle()
    finally:legacy.SCRIPTS=original
    stream=io.BytesIO(raw)
    with zipfile.ZipFile(stream,'a',compression=zipfile.ZIP_DEFLATED) as archive:
        for p in sorted((BASE/'grpo/small-v1').iterdir()):
            if p.is_file():archive.writestr(p.relative_to(ROOT).as_posix(),p.read_bytes())
    raw=stream.getvalue()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for n in archive.namelist():
            if n.endswith('.py'):compile(archive.read(n),n,'exec')
    return raw,hashlib.sha256(raw).hexdigest()


def launcher(raw,digest,gpu):
    # Uses the already-pinned installation/bootstrap, but no default training or test pass.
    bootstrap=(ROOT/'scripts/colab_grpo_bootstrap.py').read_text()
    text="BUNDLE_BASE64="+repr(base64.b64encode(raw).decode())+"\nBUNDLE_SHA256="+repr(digest)+"\nNOTEBOOK=True\nRUN_DIR='/content/grpo-small-v1'\n"
    text+=bootstrap
    text+='''\nimport time
extract(BUNDLE_BASE64, BUNDLE_SHA256)
ENV['GRPO_SMALL_SOURCE_SHA']=BUNDLE_SHA256
install()
deadline=float(Path('/content/pilot-deadline.txt').read_text())
subprocess.run([PYTHON,'-u',str(REPO/'scripts/grpo_small_suite.py'),'run',
 '--directory',str(RUN),'--deadline',str(deadline)],cwd=REPO,env=ENV,check=True)
'''
    code='''from pathlib import Path
import subprocess,time,sys,json
hardware=subprocess.check_output(['nvidia-smi','--query-gpu=name,memory.total','--format=csv,noheader'],text=True).strip()
if not any(name in hardware for name in ['A100','L4','H100']):raise RuntimeError('Unexpected GPU: '+hardware)
print('PILOT_GPU_READY '+hardware,flush=True)
Path('/content/pilot-deadline.txt').write_text(str(time.time()+14400))
Path('/content/grpo-small-bootstrap.py').write_text('''+repr(text)+''')
with Path('/content/grpo-small-bootstrap.log').open('a') as log:
 process=subprocess.Popen([sys.executable,'-u','/content/grpo-small-bootstrap.py'],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
print('PILOT_WORKER_PID '+str(process.pid),flush=True)
while process.poll() is None:time.sleep(5)
if process.returncode:raise RuntimeError('Small experiment worker failed; inspect /content/grpo-small-bootstrap.log')
print('PILOT_SCRIPT_FINISHED',flush=True)
'''
    path=WORK/('launcher-'+gpu+'.py');path.write_text(code);return path


def download(client,remote,target):
    part=Path(str(target)+'.part')
    client.download(remote,str(part))
    if target.suffix=='.zip':
        with zipfile.ZipFile(part) as archive:
            if archive.testzip() is not None:raise ValueError('Corrupt artifact transfer')
    part.replace(target)


def extract(archive,target):
    target.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        if sum(i.file_size for i in z.infolist())>1024**3:raise ValueError('Unexpectedly large result archive')
        for i in z.infolist():
            if not (target/i.filename).resolve().is_relative_to(target.resolve()):raise ValueError('Unsafe result path')
            if (i.external_attr>>16)&0o170000==0o120000:raise ValueError('Unexpected symlink')
        z.extractall(target)


def main():
    from colab_cli.common import state
    from colab_cli.contents import ContentsClient as UnboundedContentsClient
    import requests
    class ContentsClient(UnboundedContentsClient):
        # The CLI client has no HTTP timeout. Bound file transfers so a stuck
        # download cannot prevent the controller from enforcing the GPU cap.
        def _request(self, method, path, params=None, json_data=None):
            response=requests.request(method,self.base_url+'/api/contents/'+quote(path.strip('/'),safe='/'),
                params={'authuser':'0','colab-runtime-proxy-token':self.token,**(params or {})},
                json=json_data,timeout=(10,60))
            if response.status_code==404:raise FileNotFoundError(path)
            response.raise_for_status()
            return None if method=='DELETE' else response.json()
    WORK.mkdir(parents=True,exist_ok=True)
    lock=(WORK/'controller.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    raw,source_hash=bundle();(WORK/'source-bundle.zip').write_bytes(raw)
    current,_=balance()
    previous=json.loads((WORK/'controller.json').read_text()) if (WORK/'controller.json').exists() else {}
    if previous.get('status')=='complete':raise RuntimeError('Pilot already complete')
    credits=previous.get('starting_compute_units',current)
    if current<MAX_UNITS or credits-current>=MAX_UNITS:raise RuntimeError('Existing pilot credit budget exhausted')
    allocated_seconds=previous.get('allocated_seconds',0.0)
    receipt={'source_bundle_sha256':source_hash,'starting_compute_units':credits,'max_compute_units':MAX_UNITS,
             'max_gpu_seconds':MAX_SECONDS,'test_queries_used':0,'started_utc':now(),'pid':os.getpid()}
    save(WORK/'controller.json',receipt)
    status(status='requesting_gpu',**receipt)
    awake=subprocess.Popen(['/usr/bin/caffeinate','-i','-w',str(os.getpid())]) if Path('/usr/bin/caffeinate').exists() else None
    attempt=max([int(p.name.split('-')[1]) for p in WORK.glob('runtime-*-*.log')]+[0])
    gpu_order=os.environ.get('GRPO_SMALL_GPU_ORDER','A100,L4,H100').split(',')
    if set(gpu_order)!={'A100','L4','H100'} or len(gpu_order)!=3:raise ValueError('Invalid GPU fallback order')
    startup_failures=0;unsupported=set()
    try:
        for gpu in __import__('itertools').cycle(gpu_order):
            if gpu in unsupported:continue
            attempt+=1;session=f'qwen-grpo-small-v1-{gpu.lower()}-{attempt}'
            log_path=WORK/f'runtime-{attempt}-{gpu}.log'
            path=launcher(raw,source_hash,gpu)
            process=None;assigned=False;ready_at=None;last_poll=last_usage=0;last_snapshot=None;complete=False;failure=None
            status(status='requesting_gpu',requested_gpu=gpu,session=session,attempt=attempt,error=None)
            try:
                with log_path.open('w') as log:
                    process=subprocess.Popen(CLI+['run','--gpu',gpu,'--session',session,'--keep','--timeout','0',str(path)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
                    allocation_deadline=time.monotonic()+15*60
                    while True:
                        text=log_path.read_text(errors='replace')
                        if 'Session READY' in text and ready_at is None:
                            ready_at=time.monotonic()
                            status(status='starting_runtime',runtime_created_utc=now())
                        if 'PILOT_GPU_READY ' in text and not assigned:
                            assigned=True
                            hardware=text.split('PILOT_GPU_READY ',1)[1].splitlines()[0]
                            status(status='gpu_assigned',hardware=hardware,assigned_utc=now())
                            print('Assigned GPU:',hardware,flush=True)
                        if ready_at is not None and allocated_seconds+time.monotonic()-ready_at>MAX_SECONDS:
                            raise TimeoutError('Four-hour GPU cap reached')
                        if not assigned and time.monotonic()>allocation_deadline:
                            raise TimeoutError('GPU allocation deadline exceeded')
                        if (assigned or 'Session READY' in text) and time.monotonic()-last_usage>=60:
                            last_usage=time.monotonic();remaining,rate=balance();used=credits-remaining
                            status(compute_units_used=used,compute_unit_rate_per_hour=rate)
                            if used+rate/60>=MAX_UNITS:raise TimeoutError('40-compute-unit cap reached')
                        if 'Session READY' in text and time.monotonic()-last_poll>=30:
                            last_poll=time.monotonic()
                            client=ContentsClient(state.get_session(session))
                            remote_status=WORK/'remote-status.json'
                            try:
                                download(client,'/content/grpo-small-v1/status.json',remote_status)
                                progress=json.loads(remote_status.read_text())
                                fingerprint=json.dumps(progress,sort_keys=True)
                                status(status='running',remote_stage=progress.get('stage'),completed=progress.get('completed',[]))
                                if fingerprint!=last_snapshot or progress.get('status')=='generation_complete':
                                    try:
                                        download(client,'/content/grpo-small-results.zip',WORK/'results.zip')
                                        extract(WORK/'results.zip',WORK/'downloaded')
                                        last_snapshot=fingerprint
                                    except Exception:
                                        pass # A stage may not have packaged its checkpoint yet.
                                for arm in ARMS:
                                    local=WORK/(arm['id']+'-adapter.zip')
                                    if not local.exists():
                                        try:download(client,'/content/grpo-small-'+arm['id']+'-adapter.zip',local)
                                        except Exception:pass
                                if progress['status']=='needs_attention':raise RuntimeError(progress.get('error','Remote pilot failed'))
                                if progress['status']=='generation_complete':
                                    downloaded=WORK/'downloaded/status.json'
                                    if downloaded.exists() and json.loads(downloaded.read_text()).get('status')=='generation_complete':
                                        complete=True;break
                            except RuntimeError:
                                raise
                            except Exception:
                                pass # Transient content API errors do not restart paid work.
                        if process.poll() is not None:
                            if not assigned and 'Session READY' not in text and ('Service Unavailable' in text or '503' in text):
                                failure='capacity';break
                            if not assigned and 'Backend rejected accelerator' in text:
                                unsupported.add(gpu);failure='unsupported'
                                if len(unsupported)==len(gpu_order):raise RuntimeError('No supported Colab GPU entitlement')
                                break
                            if not assigned and 'Connection was lost.' in text:
                                # This failure occurs before the launcher reports actual
                                # hardware; release the failed allocation before rotating.
                                startup_failures+=1
                                if startup_failures>=3:raise RuntimeError('Three Colab startup disconnects; stopping for inspection')
                                failure='startup_disconnect';break
                            if 'PILOT_SCRIPT_FINISHED' in text:
                                # One more content poll retrieves final outputs before release.
                                last_poll=0
                                if complete:break
                            else:raise RuntimeError('Colab worker ended; inspect '+str(log_path))
                        time.sleep(5)
            finally:
                if assigned or (log_path.exists() and 'Session READY' in log_path.read_text(errors='replace')):
                    # Attempt a lightweight diagnostic download even on a paid-stage failure.
                    try:
                        client=ContentsClient(state.get_session(session))
                        download(client,'/content/grpo-small-bootstrap.log',WORK/f'bootstrap-{attempt}.log')
                    except Exception:pass
                subprocess.run(CLI+['stop','-s',session],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                if process is not None and process.poll() is None:process.terminate()
                if ready_at is not None:allocated_seconds+=time.monotonic()-ready_at
                receipt['allocated_seconds']=allocated_seconds
                save(WORK/'controller.json',receipt)
            if complete:
                end,_=balance();receipt.update(status='gpu_released_cpu_validation',compute_units_used=credits-end,gpu_released=True)
                save(WORK/'controller.json',receipt);status(**receipt)
                # No GPU is held while checking SQL results and timing on the Mac.
                with (WORK/'cpu-validation.log').open('a') as log:
                    subprocess.run(['uv','run','scripts/evaluate_grpo_small.py','--directory',str(WORK/'downloaded')],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
                final=json.loads((WORK/'downloaded/small_experiments.summary.json').read_text())
                save(BASE/'grpo_small_v1.summary.json',final)
                shutil.copy2(WORK/'downloaded/small_experiments.csv',BASE/'grpo_small_v1.csv')
                visible=WORK.resolve().parents[1]
                for name in ['grpo_small_v1.summary.json','grpo_small_v1.csv']:
                    if (BASE/name).resolve()!=(visible/name).resolve():shutil.copy2(BASE/name,visible/name)
                receipt.update(status='complete',finished_utc=now());save(WORK/'controller.json',receipt);status(**receipt)
                return
            if failure in ('capacity','startup_disconnect','unsupported'):
                print(gpu,failure+'; trying next GPU',flush=True)
                if attempt%3==0:time.sleep(120)
                continue
            raise RuntimeError('Pilot stopped without complete outputs')
    except BaseException as error:
        status(status='needs_attention',error=f'{type(error).__name__}: {error}')
        raise
    finally:
        if awake:awake.terminate()


if __name__=='__main__':main()
