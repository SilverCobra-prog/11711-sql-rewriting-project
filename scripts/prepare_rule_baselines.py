"""Fetch pinned released implementations and remove stale JAR signature metadata.

No bytecode is modified. Upstream R-Bot also documents removing DUMMY.SF/DSA.
Dependencies: duckdb==1.4.3 JPype1 boto3[crt]. Java >=11 is required.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

SOURCES = {
    'LLM4Rewrite': ('https://github.com/curtis-sun/LLM4Rewrite', 'c9c90e5d7867888c3aaba86e4fc9e6d48f53b375',
                   'CalciteRewrite/out/artifacts/LearnedRewrite_jar/LearnedRewrite.jar', 'rbot-calcite-runtime.jar'),
    'LearnedRewrite': ('https://github.com/XuanheZhou/LearnedRewrite', '4fd732bff7b8443e16f5b8400628c9048438397e',
                      'rewriter_java.jar', 'learned-runtime.jar'),
    'LLM-R2': ('https://github.com/DAMO-NLP-SG/LLM-R2', '91ba530b45b1353d6d2cc45d816dfefc34dbad92',
               'src/rewriter_java.jar', 'llmr2-runtime.jar'),
}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path('/private/tmp/sql-rule-baselines'))
    args = p.parse_args()
    args.root.mkdir(parents=True, exist_ok=True)
    receipt = {}
    for name, (url, commit, jar, output) in SOURCES.items():
        target = args.root / name
        if not target.exists():
            subprocess.run(['git', 'clone', '--filter=blob:none', url, str(target)], check=True)
            subprocess.run(['git', '-C', str(target), 'checkout', '--detach', commit], check=True)
        head = subprocess.check_output(['git', '-C', str(target), 'rev-parse', 'HEAD'], text=True).strip()
        if head != commit:
            raise ValueError(f'{target} has unexpected commit {head}; expected {commit}')
        src, dst = target / jar, args.root / output
        removed = []
        with zipfile.ZipFile(src) as source, zipfile.ZipFile(dst, 'w') as out:
            for info in source.infolist():
                if info.filename.upper().startswith('META-INF/') and info.filename.upper().endswith(('.SF', '.RSA', '.DSA')):
                    removed.append(info.filename)
                else:
                    out.writestr(info, source.read(info.filename))
        receipt[name] = dict(repository=url, commit=commit, upstream_jar=jar,
                             upstream_jar_sha256=hashlib.sha256(src.read_bytes()).hexdigest(),
                             runtime_jar=output, runtime_jar_sha256=hashlib.sha256(dst.read_bytes()).hexdigest(),
                             removed_signature_metadata=removed)
    path = args.root / 'sources.json'
    path.write_text(json.dumps(receipt, indent=2) + '\n')
    print(path)


if __name__ == '__main__':
    main()
