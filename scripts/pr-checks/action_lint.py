#!/usr/bin/env python3
"""GitHub Actions 워크플로 파일을 검사하고 PR 코멘트 본문을 만든다.

action-lint.yml 이 부른다. 표준 라이브러리만 쓴다. actionlint 가 필요하고, shellcheck 가 있으면 run 의 셸도 본다.

  action_lint.py --marker '<!-- action-lint -->' --out comment.md [--root .] [--actions-dir .kenshin579-actions]
                 [--language ko|en] [--compare-base SHA]

1. 파일 자체: .github/workflows 의 *.yml·*.yaml 을 actionlint 로 본다
2. 부르는 쪽: actionlint 는 './' 로 부르는 공용 워크플로만 파일·입력·시크릿을 확인한다. 그래서 임시 폴더에 복사해
   kenshin579/actions/…@main 을 그 자리에 둔 이 저장소의 './' 경로로 바꾸고 돌린다. 한 줄 안에서만 바꿔 줄 번호는 같다
3. 불리는 쪽(--compare-base): base 와 비교해 부르는 저장소가 깨질 수 있는 변경을 찾는다. yq 가 필요하고, 경고만 한다

실패(종료 코드 1): actionlint 오류, shellcheck 의 error·warning. shellcheck 의 info·style 과 3번은 코멘트에만 적는다
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helm_lint import cell  # noqa: E402
from pr_checks import COMMENT_LIMIT, footer  # noqa: E402

WORKFLOWS = '.github/workflows'
SHARED = 'kenshin579/actions/'
LOCAL = './.kenshin579-actions/'
USES = re.compile(r'''^(\s*(?:-\s+)?uses:\s*['"]?)''' + re.escape(SHARED) + r'''(\.github/workflows/[^@\s'"]+)@main(?=['"\s]|$)''', re.M)
SEVERITY = re.compile(r'\bSC\d+:(\w+):')

TEXT = {
    'ko': {
        'pass': 'Action lint 통과 (파일 {n}개)', 'fail': 'Action lint 오류 {n}개', 'none': '검사할 워크플로 파일이 없다',
        'where': '위치', 'what': '내용', 'notes': '셸 스크립트의 가벼운 지적 {n}개 (실패로 세지 않음)', 'more': '그 밖에 {n}개',
        'breaking': '부르는 저장소가 깨질 수 있는 변경 {n}개 (실패로 세지 않음)', 'file': '파일', 'change': '바뀐 것',
        'find': '부르는 곳 찾기 (저장소들이 모인 폴더에서):', 'run': '실행 기록',
        'removed': '파일이 없어졌다', 'renamed': '이름이 `{new}` 로 바뀌었다', 'uncallable': '`workflow_call` 이 없어져 부를 수 없다',
        'gone': '{kind} `{name}` 이 없어졌다', 'type': '입력 `{name}` 의 타입이 바뀌었다 ({old} → {new})',
        'required': '{kind} `{name}` 이 새로 필수가 되었다', 'inputs': '입력', 'secrets': '시크릿', 'outputs': '출력',
    },
    'en': {
        'pass': 'Action lint passed ({n} files)', 'fail': 'Action lint found {n} error(s)', 'none': 'No workflow files to check',
        'where': 'Location', 'what': 'Message', 'notes': '{n} minor shell script note(s), not counted as failures', 'more': '{n} more',
        'breaking': '{n} change(s) that may break calling repositories, not counted as failures', 'file': 'File', 'change': 'Change',
        'find': 'Find callers (from the folder that holds the repositories):', 'run': 'Run log',
        'removed': 'The file was removed', 'renamed': 'Renamed to `{new}`', 'uncallable': '`workflow_call` was removed, so it can no longer be called',
        'gone': 'The {kind} `{name}` was removed', 'type': 'The type of input `{name}` changed ({old} → {new})',
        'required': 'The {kind} `{name}` is now required', 'inputs': 'input', 'secrets': 'secret', 'outputs': 'output',
    },
}


def is_workflow(name):
    return name.endswith(('.yml', '.yaml'))


def workflow_files(root):
    d = os.path.join(root, WORKFLOWS)
    return sorted(n for n in os.listdir(d) if is_workflow(n)) if os.path.isdir(d) else []


def clean(message, tmp):
    """임시 폴더 경로와 바꿔 쓴 이름을 원래 쓴 이름으로 되돌린다"""
    message = re.sub(r': open \S+: ', ': ', message)
    message = re.sub(r'"' + re.escape(LOCAL) + r'([^"@]+)"', r'"' + SHARED + r'\1@main"', message)
    return message.replace(LOCAL, SHARED).replace(tmp + os.sep, '')


def lint(root, actions_dir):
    """(오류 목록, 가벼운 지적 목록). 항목은 {file, line, message}"""
    with tempfile.TemporaryDirectory() as d:
        tmp = os.path.realpath(d)
        shutil.copytree(os.path.join(root, '.github'), os.path.join(tmp, '.github'))
        shutil.copytree(os.path.join(actions_dir, '.github'), os.path.join(tmp, LOCAL, '.github'))
        # git 저장소가 아니면 actionlint 가 './' 경로를 확인하지 않는다
        subprocess.run(['git', 'init', '-q', tmp], check=True)
        for n in workflow_files(tmp):
            p = os.path.join(tmp, WORKFLOWS, n)
            with open(p, encoding='utf-8', newline='') as f:
                text = f.read()
            with open(p, 'w', encoding='utf-8', newline='') as f:
                f.write(USES.sub(r'\1' + LOCAL + r'\2', text))
        r = subprocess.run(['actionlint', '-format', '{{json .}}'], cwd=tmp, capture_output=True, text=True)
        if r.returncode not in (0, 1):  # 1 은 지적이 있다는 뜻이고, 나머지는 actionlint 자체의 실패다
            raise RuntimeError(f'actionlint 종료 코드 {r.returncode}: {(r.stderr or r.stdout).strip()}')
        errors, notes = [], []
        for x in json.loads(r.stdout or '[]') or []:
            item = {'file': os.path.basename(x['filepath']), 'line': x['line'], 'message': clean(x['message'], tmp)}
            m = SEVERITY.search(x['message']) if x['kind'] == 'shellcheck' else None
            (notes if m and m.group(1) in ('info', 'style') else errors).append(item)
        return errors, notes


def interface(text):
    """workflow_call 의 정의. 공용 워크플로가 아니면 None"""
    r = subprocess.run(['yq', '-p=yaml', '-o=json', '.on'], input=text, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f'yq 로 읽지 못했다: {r.stderr.strip()}')
    on = json.loads(r.stdout or 'null')
    if isinstance(on, str):
        on = [on]
    if not on or 'workflow_call' not in on:
        return None
    return (on.get('workflow_call') if isinstance(on, dict) else None) or {}


def compare(old, new, t):
    """부르는 쪽이 깨질 수 있는 변경"""
    out = []
    for kind in ('inputs', 'secrets', 'outputs'):
        a, b = old.get(kind) or {}, new.get(kind) or {}
        out += [t['gone'].format(kind=t[kind], name=n) for n in a if n not in b]
        if kind == 'outputs':
            continue
        need = lambda d, n: n in d and bool((d[n] or {}).get('required')) and 'default' not in (d[n] or {})  # noqa: E731
        out += [t['required'].format(kind=t[kind], name=n) for n in b if need(b, n) and not need(a, n)]
        if kind == 'inputs':
            for n in a:
                x, y = (a[n] or {}).get('type'), (b.get(n) or {}).get('type')
                if n in b and x != y:
                    out.append(t['type'].format(name=n, old=x, new=y))
    return out


def breaking(root, base, t):
    """[(파일, 바뀐 것 목록)]"""
    git = lambda *a: subprocess.run(['git', '-C', root, *a], capture_output=True, text=True, check=True).stdout  # noqa: E731
    renamed = {}
    for l in git('diff', '-M', '--name-status', base, 'HEAD', '--', WORKFLOWS).splitlines():
        p = l.split('\t')
        if p[0].startswith('R'):
            renamed[p[1]] = p[2]
    out = []
    for path in git('ls-tree', '--name-only', base, WORKFLOWS + '/').splitlines():
        old = interface(git('show', f'{base}:{path}')) if is_workflow(path) else None
        if old is None:
            continue
        head = os.path.join(root, path)
        if not os.path.exists(head):
            new = renamed.get(path)
            changes = [t['renamed'].format(new=os.path.basename(new)) if new else t['removed']]
        else:
            with open(head, encoding='utf-8') as f:
                now = interface(f.read())
            changes = [t['uncallable']] if now is None else compare(old, now, t)
        if changes:
            out.append((os.path.basename(path), changes))
    return out


def rows(items, limit, t):
    out = [f'| {t["where"]} | {t["what"]} |', '|---|---|']
    out += [f'| `{x["file"]}:{x["line"]}` | {cell(x["message"], 600)} |' for x in items[:limit]]
    if limit and len(items) > limit:
        out.append(f'| … | {t["more"].format(n=len(items) - limit)} |')
    return out


def render(marker, count, errors, notes, changes, t, limit=None):
    if errors:
        out = [marker, f'### ❌ {t["fail"].format(n=len(errors))}', '', *rows(errors, limit, t)]
    else:
        out = [marker, f'### ✅ {t["pass"].format(n=count) if count else t["none"]}']
    if changes:
        n = sum(len(c) for _, c in changes)
        out += ['', f'**⚠️ {t["breaking"].format(n=n)}**', '', f'| {t["file"]} | {t["change"]} |', '|---|---|']
        out += [f'| `{f}` | {"<br>".join(c[:limit])} |' for f, c in changes[:limit]]
        out += ['', t['find'], '```bash']
        out += [f"grep -rnF '{SHARED}{WORKFLOWS}/{f}' */{WORKFLOWS}" for f, _ in changes[:limit]]
        out += ['```']
    if notes:
        out += ['', f'<details><summary>{t["notes"].format(n=len(notes))}</summary>', '', *rows(notes, limit, t), '', '</details>']
    return '\n'.join(out + ['', footer().replace('[실행 기록]', f'[{t["run"]}]')]) + '\n'


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--root', default='.')
    p.add_argument('--actions-dir', default='.kenshin579-actions', help='kenshin579/actions 를 받아 둔 폴더')
    p.add_argument('--language', default='ko', choices=sorted(TEXT))
    p.add_argument('--compare-base', default='', help='주면 이 커밋과 공용 워크플로의 입력·시크릿·출력을 비교한다')
    p.add_argument('--marker', required=True)
    p.add_argument('--out', required=True)
    a = p.parse_args(argv)
    t = TEXT[a.language]

    files = workflow_files(a.root)
    errors, notes = lint(a.root, a.actions_dir) if files else ([], [])
    changes = breaking(a.root, a.compare_base, t) if a.compare_base else []

    for level, items in (('error', errors), ('notice', notes)):
        for x in items:
            message = x['message'].replace('%', '%25').replace('\r', '').replace('\n', '%0A')
            print(f'::{level} file={WORKFLOWS}/{x["file"]},line={x["line"]}::{message}')
    for f, c in changes:
        print(f'::warning file={WORKFLOWS}/{f}::' + ' / '.join(c))

    body = render(a.marker, len(files), errors, notes, changes, t)
    for n in (50, 10):
        if len(body) <= COMMENT_LIMIT:
            break
        body = render(a.marker, len(files), errors, notes, changes, t, limit=n)
    with open(a.out, 'w', encoding='utf-8') as f:
        f.write(body[:COMMENT_LIMIT])
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(body.split('\n', 1)[1])
    print(f'파일 {len(files)}개, 오류 {len(errors)}개, 가벼운 지적 {len(notes)}개, 깨질 수 있는 변경 {sum(len(c) for _, c in changes)}개')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
