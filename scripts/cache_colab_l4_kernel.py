"""Recover the numerically verified CP313/sm89 kernel wheel for AWS reuse.

This reads an existing Colab environment only; it allocates no runtime and
executes no notebook cells. Installed RECORD is regenerated for the wheel.
"""
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import zipfile
from grpo_common import BASE,checksum
from grpo_small_common import save


def main():
    from colab_cli.common import state
    from colab_cli.contents import ContentsClient
    client=ContentsClient(state.get_session('qwen-grpo-small-v1-l4-8'))
    target=BASE/'results/grpo-aws200-v1/kernel';target.mkdir(parents=True,exist_ok=True)
    receipt=target/'colab-build.json'
    client.download('/content/qwen-vllm-setup-complete.json',str(receipt))
    metadata=json.loads(receipt.read_text())
    if metadata['status']!='ready' or metadata['cuda_arch']!='sm_89':raise ValueError('Wrong kernel build architecture')
    root='/content/qwen-vllm-env/lib/python3.13/site-packages'
    listing=client.list_dir(root)['content']
    names=[r['name'] for r in listing if r['name']=='causal_conv1d' or r['name'].startswith('causal_conv1d-1.7.0.dist-info') or (r['name'].startswith('causal_conv1d_cuda') and r['name'].endswith('.so'))]
    if len(names)!=3:raise ValueError('Unexpected installed kernel layout')
    files=[]
    def collect(remote,relative):
        data=client.list_dir(remote)
        if data['type']=='directory':
            for child in data['content']:
                if child['name']!='__pycache__':collect(remote+'/'+child['name'],relative+'/'+child['name'])
        elif Path(relative).name not in ['RECORD','INSTALLER','REQUESTED','direct_url.json']:
            local=target/'installed'/relative;local.parent.mkdir(parents=True,exist_ok=True)
            client.download(remote,str(local));files.append((relative,local.read_bytes()))
    for name in names:collect(root+'/'+name,name)
    wheel=target/'causal_conv1d-1.7.0-cp313-cp313-linux_x86_64.whl'
    record=next(name for name in names if name.endswith('.dist-info'))+'/RECORD'
    rows=io.StringIO();writer=csv.writer(rows,lineterminator='\n')
    with zipfile.ZipFile(wheel,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        for name,data in files:
            archive.writestr(name,data)
            writer.writerow([name,'sha256='+base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode(),len(data)])
        writer.writerow([record,'','']);archive.writestr(record,rows.getvalue())
    save(target/'receipt.json',{'sha256':checksum(wheel),'filename':wheel.name,'source':metadata,
        'reuse_requires':'Linux x86_64; CPython3.13; torch2.14.0/CUDA13; NVIDIA sm89; rerun numerical check on AWS'})
    print('Recovered verified L4 kernel wheel:',wheel.name,checksum(wheel))


if __name__=='__main__':main()
