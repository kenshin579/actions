#!/usr/bin/env python3
"""PR 검사 단계를 돌리고 결과를 모아 PR 코멘트 본문을 만든다.

pr-test.yml 이 부른다. 표준 라이브러리만 쓴다.

  pr_checks.py plan                                     바뀐 파일로 돌릴 쪽을 고르고 단계를 미리 적는다 (환경 변수로 입력)
  pr_checks.py expect  --id ID --title 제목            돌릴 단계를 미리 적는다 (준비 중 실패해도 표에 남게)
  pr_checks.py run     --id ID --title 제목 [--parse 종류] [--needs ID] [--cover 파일] -- 명령…
  pr_checks.py skip    --id ID --title 제목 --reason 이유
  pr_checks.py report  --title 제목 --marker 표시 --out 파일
  pr_checks.py verdict                                  실패가 하나라도 있으면 종료 코드 1

결과는 $PR_CHECKS_DIR/results.json 에 쌓인다 (기본 $RUNNER_TEMP/pr-checks).
"""
import argparse
import collections
import json
import os
import re
import subprocess
import sys

MAX_ITEMS = 20       # 실패 목록에 보일 최대 개수
TAIL_LINES = 60      # 실패한 단계의 출력에서 보일 마지막 줄 수
COMMENT_LIMIT = 60000  # GitHub 코멘트는 65,536자까지

ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')
ICON = {'pass': '✅ 통과', 'fail': '❌ 실패', 'skip': '⏭️ 건너뜀', 'pending': '❌ 못 돌림'}


def results_path():
    d = os.environ.get('PR_CHECKS_DIR') or os.path.join(os.environ.get('RUNNER_TEMP', '/tmp'), 'pr-checks')
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, 'results.json')


def load():
    try:
        with open(results_path(), encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def save(steps):
    with open(results_path(), 'w', encoding='utf-8') as f:
        json.dump(steps, f, ensure_ascii=False, indent=1)


def upsert(step_id, **fields):
    steps = load()
    for s in steps:
        if s['id'] == step_id:
            s.update(fields)
            break
    else:
        steps.append({'id': step_id, 'status': 'pending', 'failed': [], 'note': '', 'reason': '', 'tail': [], **fields})
    save(steps)


def find(step_id):
    return next((s for s in load() if s['id'] == step_id), None)


# ---- 출력 해석 -------------------------------------------------------------

def dedupe(items):
    seen, out = set(), []
    for i in items:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def parse_vet(lines):
    out = []
    for l in lines:
        m = re.match(r'^(?:vet: )?(\S+?\.go):(\d+):(?:\d+:)? (.+)$', l)
        if m:
            out.append(f'{m[1]}:{m[2]} {m[3]}')
    return dedupe(out)


def parse_tsc(lines):
    out = []
    for l in lines:
        m = (re.match(r'^(.+?\.[cm]?tsx?)\((\d+),\d+\): error (TS\d+): (.+)$', l)
             or re.match(r'^(.+?\.[cm]?tsx?):(\d+):\d+ - error (TS\d+): (.+)$', l))
        if m:
            out.append(f'{m[1]}:{m[2]} {m[3]}: {m[4]}')
    return dedupe(out)


def parse_vitest(lines):
    out = []
    for l in lines:
        m = re.match(r'^\s*FAIL\s+(.+?)\s*$', l)
        if m:
            out.append(m[1])
    return dedupe(out)


def parse_pytest(lines):
    out = []
    for l in lines:
        m = re.match(r'^(FAILED|ERROR) (\S+)', l)
        if m:
            out.append(m[2] if m[1] == 'FAILED' else f'{m[2]} (ERROR)')
    return dedupe(out)


PARSERS = {'vet': parse_vet, 'tsc': parse_tsc, 'vitest': parse_vitest, 'pytest': parse_pytest}


class GoTest:
    """go test -json 의 줄을 사람이 읽는 출력으로 바꾸고 실패한 테스트를 모은다"""

    def __init__(self, module):
        self.module = module
        self.failed = []       # (패키지, 테스트)
        self.failed_pkgs = []  # 테스트 없이 실패한 패키지 (빌드 실패 등)
        self.build_failed = set()

    def short(self, pkg):
        """모듈 경로를 뗀 패키지 경로. 모듈 루트 패키지는 빈 문자열"""
        if self.module and (pkg == self.module or pkg.startswith(self.module + '/')):
            return pkg[len(self.module):].lstrip('/')
        return pkg

    def line(self, raw):
        try:
            ev = json.loads(raw)
        except ValueError:
            return raw
        if not isinstance(ev, dict):
            return raw
        pkg = ev.get('Package') or ev.get('ImportPath') or ''
        act = ev.get('Action')
        if act == 'fail':
            if ev.get('Test'):
                self.failed.append((pkg, ev['Test']))
            elif pkg:
                self.failed_pkgs.append(pkg)
                if ev.get('FailedBuild'):
                    self.build_failed.add(pkg)
        if act in ('output', 'build-output'):
            return ev.get('Output', '').rstrip('\n')
        return None

    def names(self):
        tests = [f'{self.short(p)} {t}'.strip() for p, t in self.failed]
        # 하위 테스트가 실패하면 부모도 실패로 찍힌다. 가장 안쪽만 남긴다
        tests = [t for t in tests if not any(o != t and o.startswith(t + '/') for o in tests)]
        with_tests = {p for p, _ in self.failed}
        pkgs = [f'{self.short(p) or p} ({"빌드" if p in self.build_failed else "패키지"} 실패)'
                for p in self.failed_pkgs if p not in with_tests]
        return dedupe(tests + pkgs)


def go_module(cwd):
    try:
        with open(os.path.join(cwd, 'go.mod'), encoding='utf-8') as f:
            m = re.search(r'^module\s+(\S+)', f.read(), re.M)
            return m[1] if m else ''
    except FileNotFoundError:
        return ''


def coverage(cwd, cover):
    path = os.path.join(cwd, cover)
    if not os.path.exists(path):
        return ''
    r = subprocess.run(['go', 'tool', 'cover', f'-func={cover}'], cwd=cwd, capture_output=True, text=True)
    last = (r.stdout.strip().splitlines() or [''])[-1]
    m = re.search(r'(\d+(?:\.\d+)?%)\s*$', last)
    return f'커버리지 {m[1]}' if m else ''


# ---- 명령 ------------------------------------------------------------------

STEPS = {
    'go': [('go-vet', 'Go vet'), ('go-test', 'Go test')],
    'python': [('py-install', 'Python 설치'), ('py-test', 'pytest')],
    'npm': [('fe-install', '프런트 설치'), ('fe-test', '프런트 test'), ('fe-check', '프런트 타입 검사')],
}
STEPS['pnpm'] = STEPS['npm']


def pr_files():
    """PR 이 바꾼 파일. pull_request 이벤트의 merge 커밋을 받았으므로 첫 부모와 비교한다. 모르면 None"""
    if not os.environ.get('GITHUB_EVENT_NAME', '').startswith('pull_request'):
        return None
    r = subprocess.run(['git', 'diff', '--name-only', 'HEAD^1', 'HEAD'], capture_output=True, text=True)
    if r.returncode != 0:
        print(f'::warning::바뀐 파일을 읽지 못해 모두 돌린다 ({r.stderr.strip()})')
        return None
    return [l for l in r.stdout.splitlines() if l]


def touched(files, d, other):
    d = d.strip('/').removeprefix('./')
    if d in ('', '.'):
        o = other.strip('/') + '/' if other else None
        return any(not (o and f.startswith(o)) for f in files)
    return any(f.startswith(d + '/') for f in files)


def write_output(**kv):
    out = os.environ.get('GITHUB_OUTPUT')
    lines = [f'{k}={v}' for k, v in kv.items()]
    if out:
        with open(out, 'a', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
    print('\n'.join(lines))


def cmd_plan(a):
    env = os.environ.get
    be, fe = env('BACKEND', 'none'), env('FRONTEND', 'none')
    be_dir, fe_dir = env('BACKEND_DIR', 'backend'), env('FRONTEND_DIR', 'frontend')
    if be not in ('go', 'python', 'none') or fe not in ('npm', 'pnpm', 'none'):
        print(f'::error::backend 는 go·python·none, frontend 는 npm·pnpm·none 이어야 한다 (입력: {be}, {fe})')
        return 1
    files = None if env('ALWAYS_RUN') == 'true' else pr_files()
    if files is not None:
        # 문서만 바뀐 것은 검사하지 않는다. 워크플로가 바뀌면 호출 파일이 바뀐 것일 수 있어 모두 돌린다
        files = [f for f in files if not f.endswith('.md')]
        if any(f.startswith('.github/workflows/') for f in files):
            files = None
    run_be = be != 'none' and (files is None or touched(files, be_dir, fe_dir if fe != 'none' else ''))
    run_fe = fe != 'none' and (files is None or touched(files, fe_dir, ''))
    for side, lang, run in (('백엔드', be, run_be), ('프런트', fe, run_fe)):
        for step_id, title in STEPS.get(lang, []):
            if run:
                cmd_expect(argparse.Namespace(id=step_id, title=title))
            elif not step_id.endswith('-install'):
                upsert(step_id, title=title, status='skip', reason=f'{side} 파일이 안 바뀜')
    pnpm_version = env('PNPM_VERSION', '')
    if fe == 'pnpm':
        try:
            with open(os.path.join(fe_dir, 'package.json'), encoding='utf-8') as f:
                if json.load(f).get('packageManager'):
                    pnpm_version = ''  # package.json 의 packageManager 를 따른다 (둘 다 주면 pnpm/action-setup 이 실패한다)
        except (FileNotFoundError, ValueError):
            pass
    write_output(backend=str(run_be).lower(), frontend=str(run_fe).lower(),
                 any=str(run_be or run_fe).lower(), pnpm_version=pnpm_version)
    return 0


def cmd_expect(a):
    if not find(a.id):
        upsert(a.id, title=a.title)
    return 0


def cmd_skip(a):
    upsert(a.id, title=a.title, status='skip', reason=a.reason)
    print(f'{a.title}: 건너뜀 ({a.reason})')
    return 0


def cmd_run(a):
    if a.needs:
        dep = find(a.needs)
        if dep and dep['status'] != 'pass':
            upsert(a.id, title=a.title, status='skip', reason=f'{dep["title"]} 실패로 건너뜀')
            print(f'{a.title}: {dep["title"]} 이 실패해서 건너뜀')
            return 0
    cmd = a.cmd[1:] if a.cmd and a.cmd[0] == '--' else a.cmd
    cwd = a.cwd or '.'
    env = {**os.environ, 'NO_COLOR': '1', 'FORCE_COLOR': '0', 'CI': 'true'}
    gotest = GoTest(go_module(cwd)) if a.parse == 'gotest' else None
    tail = collections.deque(maxlen=TAIL_LINES)
    kept = collections.deque(maxlen=5000)  # 해석용. 아주 긴 출력에서 메모리를 지키려고 자른다
    print(f'::group::{a.title}: {" ".join(cmd)}', flush=True)
    try:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, errors='replace', bufsize=1)
    except FileNotFoundError as e:
        print('::endgroup::')
        upsert(a.id, title=a.title, status='fail', failed=[f'명령을 찾을 수 없다: {e.filename}'], tail=[])
        return 0
    for raw in p.stdout:
        raw = ANSI.sub('', raw.rstrip('\n'))
        text = gotest.line(raw) if gotest else raw
        if text is None:
            continue
        for l in text.split('\n'):
            print(l, flush=True)
            if l.startswith('::'):
                continue  # vitest 등이 내는 워크플로 명령(::error …)은 실행 화면 주석으로만 쓰고 코멘트에는 넣지 않는다
            tail.append(l)
            kept.append(l)
    code = p.wait()
    print('::endgroup::', flush=True)
    lines = list(kept)
    if gotest:
        failed = gotest.names()
    elif a.parse:
        failed = PARSERS[a.parse](lines)
    else:
        failed = []
    status = 'pass' if code == 0 else 'fail'
    note = coverage(cwd, a.cover) if a.cover and status == 'pass' else ''
    if status == 'fail':
        print(f'::error::{a.title} 실패 (종료 코드 {code})')
    upsert(a.id, title=a.title, status=status, failed=failed, note=note,
           tail=list(tail) if status == 'fail' else [], code=code)
    return 0


def fence(text):
    """본문 안의 백틱보다 긴 울타리를 고른다"""
    longest = max((len(m) for m in re.findall(r'`+', text)), default=0)
    return '`' * max(3, longest + 1)


def footer():
    sha = (os.environ.get('PR_HEAD_SHA') or os.environ.get('GITHUB_SHA') or '')[:7]
    server = os.environ.get('GITHUB_SERVER_URL', 'https://github.com')
    repo, run = os.environ.get('GITHUB_REPOSITORY'), os.environ.get('GITHUB_RUN_ID')
    parts = [f'`{sha}`'] if sha else []
    if repo and run:
        attempt = os.environ.get('GITHUB_RUN_ATTEMPT', '1')
        parts.append(f'[실행 기록]({server}/{repo}/actions/runs/{run}/attempts/{attempt})')
    return ' · '.join(parts)


def render(title, marker, steps, tail_lines=TAIL_LINES):
    ran = [s for s in steps if s['status'] != 'skip']
    bad = [s for s in steps if s['status'] in ('fail', 'pending')]
    if bad:
        head = f'### ❌ {title} 실패'
    elif ran:
        head = f'### ✅ {title} 통과'
    else:
        head = f'### ⏭️ {title} 건너뜀'
    out = [marker, head, '', '| 검사 | 결과 | 메모 |', '|---|---|---|']
    for s in steps:
        if s['id'].endswith('-install') and s['status'] == 'pass':
            continue  # 설치는 실패했을 때만 보인다
        memo = s.get('note') or s.get('reason') or ''
        if s['status'] == 'fail' and s.get('failed'):
            memo = (memo + ' · ' if memo else '') + f'{len(s["failed"])}개'
        if s['status'] == 'pending':
            memo = '앞 단계(설치 등)가 실패해서 돌지 못했다'
        out.append(f'| {s["title"]} | {ICON[s["status"]]} | {memo} |')
    for s in bad:
        if s['status'] == 'pending':
            continue
        out += ['', f'<details open><summary>{s["title"]}: 실패 {len(s.get("failed") or [])}개</summary>', '']
        items = s.get('failed') or []
        for i in items[:MAX_ITEMS]:
            out.append(f'- `{i.replace("`", "")}`')
        if len(items) > MAX_ITEMS:
            out.append(f'- … 그 밖에 {len(items) - MAX_ITEMS}개')
        tail = (s.get('tail') or [])[-tail_lines:]
        if tail:
            body = '\n'.join(tail)
            f = fence(body)
            out += ['', f'출력 마지막 {len(tail)}줄', '', f + 'text', body, f]
        out += ['', '</details>']
    out += ['', footer()]
    return '\n'.join(out) + '\n'


def cmd_report(a):
    steps = load()
    body = render(a.title, a.marker, steps)
    # 너무 길면 출력 줄을 줄여 다시 만든다
    for n in (30, 10, 0):
        if len(body) <= COMMENT_LIMIT:
            break
        body = render(a.title, a.marker, steps, tail_lines=n)
    body = body[:COMMENT_LIMIT]
    with open(a.out, 'w', encoding='utf-8') as f:
        f.write(body)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(body.split('\n', 1)[1])
    print(body)
    return 0


def cmd_verdict(a):
    bad = [s['title'] for s in load() if s['status'] in ('fail', 'pending')]
    if bad:
        print('::error::실패한 검사: ' + ', '.join(bad))
        return 1
    print('모든 검사 통과 (또는 건너뜀)')
    return 0


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='action', required=True)
    sub.add_parser('plan')
    e = sub.add_parser('expect')
    e.add_argument('--id', required=True)
    e.add_argument('--title', required=True)
    s = sub.add_parser('skip')
    s.add_argument('--id', required=True)
    s.add_argument('--title', required=True)
    s.add_argument('--reason', required=True)
    r = sub.add_parser('run')
    r.add_argument('--id', required=True)
    r.add_argument('--title', required=True)
    r.add_argument('--parse', choices=['gotest', *PARSERS])
    r.add_argument('--needs')
    r.add_argument('--cover', help='go test -coverprofile 파일 (cwd 기준)')
    r.add_argument('--cwd')
    r.add_argument('cmd', nargs=argparse.REMAINDER)
    rp = sub.add_parser('report')
    rp.add_argument('--title', required=True)
    rp.add_argument('--marker', required=True)
    rp.add_argument('--out', required=True)
    sub.add_parser('verdict')
    a = p.parse_args(argv)
    return {'plan': cmd_plan, 'expect': cmd_expect, 'skip': cmd_skip, 'run': cmd_run, 'report': cmd_report,
            'verdict': cmd_verdict}[a.action](a)


if __name__ == '__main__':
    sys.exit(main())
