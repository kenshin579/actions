#!/usr/bin/env python3
"""차트 폴더 아래 모든 차트를 helm lint 하고 PR 코멘트 본문을 만든다.

helm-lint.yml 이 부른다. 표준 라이브러리만 쓴다.

  helm_lint.py --charts-dir charts [--overlay values-x.yaml] [--exclude _deprecated] [--base SHA]
               --marker '<!-- helm-lint -->' --out comment.md

- Chart.yaml 이 있는 폴더를 모두 찾는다(하위 폴더 안의 차트 포함, 차트 안의 charts/ 는 의존 차트라 제외)
- 의존 차트(dependencies)가 있는 차트는 PR 에서 바뀌었을 때만 helm dependency update 를 한다.
  안 바뀌었으면 받지 않고 lint 한다
- 의존 차트 때문에 늘 나오고 고칠 것이 없는 WARNING 두 가지는 코멘트에서 뺀다(로그에는 남는다. expected_warning)
- overlay 파일이 차트 폴더에 있으면 -f 로 더한다(values.yaml 은 helm 이 늘 읽는다)
- ERROR 가 있거나 lint 가 실패한 차트가 하나라도 있으면 종료 코드 1
"""
import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pr_checks import COMMENT_LIMIT, footer  # noqa: E402

SUMMARY = re.compile(r'^Error: \d+ chart\(s\) linted, \d+ chart\(s\) failed')
NO_TEMPLATES = re.compile(r'^templates/?: directory does not exist$')
MISSING_DEPS = re.compile(r'(^|: )chart directory is missing these dependencies: ')


def find_charts(root, exclude):
    found = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in exclude)
        if 'Chart.yaml' in files:
            found.append(d)
            # 차트 안의 charts/ 는 의존 차트, templates/ 는 차트가 아니다
            dirs[:] = [x for x in dirs if x not in ('charts', 'templates')]
    return sorted(found)


def changed_files(base):
    if not base:
        return None
    r = subprocess.run(['git', 'diff', '--name-only', base, 'HEAD'], capture_output=True, text=True)
    if r.returncode != 0:
        print(f'::warning::바뀐 파일을 읽지 못했다 ({r.stderr.strip()}). 의존 차트는 모두 받는다')
        return None
    return [l for l in r.stdout.splitlines() if l]


def has_dependencies(chart):
    with open(os.path.join(chart, 'Chart.yaml'), encoding='utf-8') as f:
        # 목록을 들여 쓰지 않거나 사이에 주석이 있어도 된다
        return re.search(r'^dependencies:\s*(?:#.*\n\s*)*-\s', f.read(), re.M) is not None


def vendored(chart):
    d = os.path.join(chart, 'charts')
    return os.path.isdir(d) and any(not n.startswith('.') for n in os.listdir(d))


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def expected_warning(text, provided):
    """의존 차트가 있는 차트에서 늘 나오는 경고인지. provided 는 의존 차트가 charts/ 에 있어야 하는지(받았거나 저장소에 있다)"""
    # 다른 차트를 감싸기만 하는 차트에는 templates/ 가 없다
    if NO_TEMPLATES.search(text):
        return True
    # 받지 않았으니 없는 것이 당연하다. 받았는데도 없으면 진짜 문제다
    return not provided and MISSING_DEPS.search(text) is not None


def lint_chart(chart, overlay, changed):
    """(오류 목록, 경고 목록, 출력, 의존 차트를 받았는지)"""
    log, fetched = [], False
    rel = chart.rstrip('/') + '/'
    touched = changed is None or any(f.startswith(rel) for f in changed)
    deps = has_dependencies(chart)
    if deps and touched and not vendored(chart):
        code, out = run(['helm', 'dependency', 'update', chart])
        log.append(f'$ helm dependency update {chart}\n{out}')
        if code != 0:
            last = (out.splitlines() or ['실패'])[-1]
            return [f'의존 차트를 받지 못했다: {last}'], [], '\n'.join(log), False
        fetched = True
    cmd = ['helm', 'lint', chart]
    if overlay and os.path.exists(os.path.join(chart, overlay)):
        cmd += ['-f', os.path.join(chart, overlay)]
    code, out = run(cmd)
    out = out.replace(os.getcwd() + os.sep, '')  # 경고 속 절대 경로를 저장소 기준으로
    log.append(f'$ {" ".join(cmd)}\n{out}')
    errors, warnings = [], []
    cur = None  # helm v4 는 오류 하나를 들여 쓴 여러 줄로 이어 쓴다
    for raw in out.splitlines():
        l = raw.strip()
        if l.startswith('[ERROR]'):
            cur = errors
            errors.append(l[len('[ERROR]'):].strip())
        elif l.startswith('[WARNING]'):
            cur = warnings
            warnings.append(l[len('[WARNING]'):].strip())
        elif l.startswith('Error:') and not SUMMARY.match(l):
            cur = errors
            errors.append(l[len('Error:'):].strip())
        elif cur is not None and l and raw[:1].isspace():
            cur[-1] += ' ' + l
        else:
            cur = None
    if code != 0 and not errors:
        errors.append(f'helm lint 종료 코드 {code}')
    if deps:
        provided = fetched or vendored(chart)
        warnings = [w for w in warnings if not expected_warning(w, provided)]
    return errors, warnings, '\n'.join(log), fetched


def cell(text, limit=300):
    text = re.sub(r'\s+', ' ', text).replace('`', "'")
    # 표 칸 안이라 HTML 로 읽히지 않게 막는다 (<.Values.x> 같은 것이 사라진다)
    text = text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('|', '\\|')
    return text if len(text) <= limit else text[:limit] + '…'


def render(marker, total, results, limit_rows=None):
    failed = [(c, e) for c, e, _ in results if e]
    warned = [(c, w) for c, e, w in results if w and not e]
    if failed:
        out = [marker, f'### ❌ helm lint {total}개 중 {len(failed)}개 실패', '', '| 차트 | 오류 |', '|---|---|']
        for c, errs in failed[:limit_rows]:
            out.append(f'| `{c}` | {"<br>".join(cell(e) for e in errs[:5])} |')
        if limit_rows and len(failed) > limit_rows:
            out.append(f'| … | 그 밖에 {len(failed) - limit_rows}개 |')
    else:
        out = [marker, f'### ✅ helm lint {total}개 모두 통과']
    if warned:
        n = sum(len(w) for _, w in warned)
        out += ['', f'<details><summary>경고 {n}개 (차트 {len(warned)}개, 실패로 세지 않음)</summary>', '',
                '| 차트 | 경고 |', '|---|---|']
        for c, ws in warned[:limit_rows]:
            out.append(f'| `{c}` | {"<br>".join(cell(w) for w in ws[:5])} |')
        out += ['', '</details>']
    out += ['', footer()]
    return '\n'.join(out) + '\n'


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--charts-dir', default='charts')
    p.add_argument('--overlay', default='')
    p.add_argument('--exclude', default='_deprecated', help='쉼표로 나눈 폴더 이름')
    p.add_argument('--base', default='')
    p.add_argument('--marker', required=True)
    p.add_argument('--out', required=True)
    a = p.parse_args(argv)

    exclude = {x.strip() for x in a.exclude.split(',') if x.strip()}
    charts = find_charts(a.charts_dir, exclude)
    if not charts:
        print(f'::error::{a.charts_dir} 아래에 Chart.yaml 이 없다')
        return 1
    changed = changed_files(a.base)
    results = []
    for c in charts:
        errors, warnings, log, fetched = lint_chart(c, a.overlay, changed)
        mark = '실패' if errors else '통과'
        print(f'::group::{c}: {mark}' + (' (의존 차트 받음)' if fetched else ''))
        print(log)
        print('::endgroup::')
        if errors:
            print(f'::error::{c}: ' + ' / '.join(errors[:3]))
        results.append((c, errors, warnings))

    body = render(a.marker, len(charts), results)
    for n in (50, 10):
        if len(body) <= COMMENT_LIMIT:
            break
        body = render(a.marker, len(charts), results, limit_rows=n)
    with open(a.out, 'w', encoding='utf-8') as f:
        f.write(body[:COMMENT_LIMIT])
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(body.split('\n', 1)[1])
    bad = sum(1 for _, e, _ in results if e)
    print(f'{len(charts)}개 중 {bad}개 실패')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
