#!/usr/bin/env python3
"""PR 을 리뷰할지 정하고, Claude 가 낸 결과를 PR 댓글로 단다.

claude-review.yml 이 부른다. 표준 라이브러리만 쓴다.

  claude_review.py plan                 리뷰할지 정하고 PR 제목·본문 파일을 쓴다 (review job)
  claude_review.py collect              Claude 의 실행 결과를 job 출력으로 정리한다 (review job)
  claude_review.py publish --out 파일   critical 을 줄 댓글로 달고 요약 코멘트 본문을 쓴다 (comment job)

리뷰하는 Claude 는 결과를 JSON 으로만 내고 GitHub 에 쓰지 않는다. 댓글은 publish 만 단다.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

MARKER = '<!-- claude-review -->'                    # 요약 코멘트. PR 마다 하나
CRITICAL_MARKER = '<!-- claude-review-critical -->'  # critical 댓글마다
STATE = re.compile(r'<!-- claude-review-state (\{.*?\}) -->')
BOT = 'github-actions[bot]'
MAX_REVIEWS = 2    # 처음 한 번, critical 을 고친 뒤 한 번
SAME_PLACE = 10    # 열린 critical 댓글과 이만큼 가까우면 새로 달지 않는다
MAX_TEXT = 1500    # 항목 하나의 글자 수
INFO_FILE = '.pr-info.md'
SCHEMA = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      '..', '..', 'plugins', 'pr-review', 'skills', 'review', 'findings.schema.json')

# 이것만 바뀐 PR 은 리뷰하지 않는다: 글, 그림, 잠금 파일
SKIP_FILES = re.compile(
    r'(\.(md|mdx|txt|png|jpe?g|gif|svg|webp|avif|ico|pdf|mp4|webm)'
    r'|(^|/)(package-lock\.json|pnpm-lock\.yaml|yarn\.lock|go\.sum|uv\.lock|poetry\.lock|LICENSE))$', re.I)


# ---- GitHub ----------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(f'{status} {message}')
        self.status = status


class GitHub:
    def __init__(self, token, repo, api='https://api.github.com'):
        self.token, self.repo, self.api = token, repo, api

    def call(self, method, path, body=None):
        req = urllib.request.Request(
            self.api + path, method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={'Authorization': f'Bearer {self.token}', 'Accept': 'application/vnd.github+json',
                     'X-GitHub-Api-Version': '2022-11-28', 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, e.read().decode(errors='replace')[:500]) from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise ApiError(0, str(e)) from e

    def pages(self, path):
        page = 1
        while True:
            got = self.call('GET', f'{path}?per_page=100&page={page}')
            yield from got
            if len(got) < 100:
                return
            page += 1

    def comments(self, pr):
        return list(self.pages(f'/repos/{self.repo}/issues/{pr}/comments'))

    def files(self, pr):
        return list(self.pages(f'/repos/{self.repo}/pulls/{pr}/files'))

    def open_criticals(self, pr):
        """아직 resolve 하지 않은 critical 댓글의 [{path, line, url}]"""
        owner, name = self.repo.split('/')
        query = '''query($owner:String!,$name:String!,$pr:Int!,$after:String){repository(owner:$owner,name:$name){
          pullRequest(number:$pr){reviewThreads(first:100,after:$after){pageInfo{hasNextPage endCursor}
          nodes{isResolved path line originalLine comments(first:1){nodes{url body author{login}}}}}}}}'''
        out, after = [], None
        while True:
            got = self.call('POST', '/graphql', {'query': query, 'variables': {
                'owner': owner, 'name': name, 'pr': pr, 'after': after}})
            if got.get('errors'):
                raise ApiError(200, json.dumps(got['errors'])[:500])
            threads = got['data']['repository']['pullRequest']['reviewThreads']
            for t in threads['nodes']:
                first = (t['comments']['nodes'] or [None])[0]
                # GraphQL 은 봇 이름에서 [bot] 을 뺀다
                if t['isResolved'] or not first or (first['author'] or {}).get('login') not in (BOT, BOT[:-5]):
                    continue
                if CRITICAL_MARKER in first['body']:
                    out.append({'path': t['path'], 'line': t['line'] or t['originalLine'], 'url': first['url']})
            if not threads['pageInfo']['hasNextPage']:
                return out
            after = threads['pageInfo']['endCursor']

    def comment_on_code(self, pr, sha, path, body, line=None):
        where = {'line': line, 'side': 'RIGHT'} if line else {'subject_type': 'file'}
        return self.call('POST', f'/repos/{self.repo}/pulls/{pr}/comments',
                         {'commit_id': sha, 'path': path, 'body': body, **where})['html_url']


def read_state(comments):
    """지난 리뷰의 {reviews, critical, sha}. 봇이 단 요약 코멘트만 믿는다"""
    for c in comments:
        user = c.get('user') or {}
        body = c.get('body') or ''
        if user.get('type') == 'Bot' and user.get('login') == BOT and body.startswith(MARKER):
            m = STATE.search(body)
            try:
                got = json.loads(m.group(1)) if m else {}
                return {'reviews': int(got.get('reviews', 0)), 'critical': int(got.get('critical', 0)),
                        'sha': str(got.get('sha', ''))}
            except (ValueError, TypeError, AttributeError):
                break
    return {'reviews': 0, 'critical': 0, 'sha': ''}


# ---- plan ------------------------------------------------------------------

def why_skip(pr, repo, files, state, has_token, attempt):
    """리뷰하지 않는 이유. 리뷰하면 None"""
    if ((pr['head'].get('repo') or {}).get('full_name')) != repo:
        return 'fork 에서 온 PR 이다'
    if pr.get('draft'):
        return 'draft PR 이다. ready for review 로 바꾸면 리뷰한다'
    if not has_token:
        return 'CLAUDE_CODE_OAUTH_TOKEN 이 이 저장소의 secret 에 없다'
    if all(SKIP_FILES.search(f) for f in files):
        return '글·그림·잠금 파일만 바뀌었다'
    if attempt > 1:
        return None  # Actions 화면에서 다시 돌리면 늘 리뷰한다
    if state['reviews'] >= MAX_REVIEWS:
        return f'이미 {state["reviews"]}번 리뷰했다. 더 필요하면 Actions 화면에서 이 실행을 다시 돌린다'
    if state['reviews'] and not state['critical']:
        return '지난 리뷰에 critical 이 없었다'
    return None


def git(*args):
    return subprocess.run(['git', *args], check=True, capture_output=True, text=True).stdout


def set_outputs(**values):
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
        for k, v in values.items():
            # 값은 모두 한 줄이다 (JSON 도 줄바꿈 없이 쓴다)
            f.write(f'{k}={" ".join(str(v).splitlines())}\n')


def load_event():
    with open(os.environ['GITHUB_EVENT_PATH'], encoding='utf-8') as f:
        return json.load(f)


def plan():
    pr = load_event().get('pull_request')
    if not pr:
        print('::error::pull_request 이벤트에서만 쓴다')
        return 1
    repo = os.environ['GITHUB_REPOSITORY']
    base = git('merge-base', pr['base']['sha'], pr['head']['sha']).strip()
    files = git('-c', 'core.quotePath=false', 'diff', '--name-only', base, pr['head']['sha']).splitlines()
    state = read_state(GitHub(os.environ['GITHUB_TOKEN'], repo).comments(pr['number']))
    reason = why_skip(pr, repo, files, state, os.environ.get('HAS_TOKEN') == 'true',
                      int(os.environ.get('GITHUB_RUN_ATTEMPT', '1')))
    set_outputs(run='false' if reason else 'true', base=base)
    if reason:
        print(f'::notice::Claude 리뷰를 건너뛴다: {reason}')
        return 0
    with open(SCHEMA, encoding='utf-8') as f:
        set_outputs(schema=json.dumps(json.load(f), ensure_ascii=False))
    with open(INFO_FILE, 'w', encoding='utf-8') as f:
        f.write(f'# {pr["title"]}\n\n{pr.get("body") or ""}\n')
    print(f'리뷰한다: 파일 {len(files)}개, {base[:7]}...{pr["head"]["sha"][:7]}')
    return 0


# ---- collect ---------------------------------------------------------------

def collect():
    """Claude 의 실행 기록에서 실패 이유와 쓴 양을 꺼낸다. 대화 내용은 찍지 않는다"""
    result = {}
    try:
        with open(os.environ.get('EXECUTION_FILE', ''), encoding='utf-8') as f:
            result = next((m for m in reversed(json.load(f)) if m.get('type') == 'result'), {})
    except (OSError, ValueError):
        pass
    if result:
        print(f'::notice::Claude 실행: {result.get("duration_ms", 0) / 1000:.0f}초, {result.get("num_turns")}턴, '
              f'API 가격으로 ${result.get("total_cost_usd") or 0:.2f}, '
              f'막힌 도구 호출 {len(result.get("permission_denials") or [])}번')
    findings, error = os.environ.get('FINDINGS', ''), ''
    if not findings:
        said = result.get('errors') or ([result['result']] if result.get('is_error') and result.get('result') else [])
        error = ' '.join(str(x) for x in said)[:300] or result.get('subtype') or 'Claude 가 결과를 내지 못했다'
        print(f'::warning::리뷰를 하지 못했다: {" ".join(error.splitlines())}')
    set_outputs(findings=findings, error=error)
    return 0


# ---- publish ---------------------------------------------------------------

def clean(text, limit=MAX_TEXT):
    """모델이 쓴 글을 댓글에 넣을 수 있게 다듬는다"""
    text = str(text).strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + '…'
    text = text.replace('<!--', '&lt;!--')
    # 코드가 아닌 곳의 @이름 은 그 사람에게 알림을 보낸다
    parts = re.split(r'(`[^`\n]*`)', text)
    return ''.join(p if i % 2 else re.sub(r'(?<!\w)@(?=\w)', '@\u200b', p) for i, p in enumerate(parts))


def one_line(text, limit=300):
    return ' '.join(clean(text, limit).split())


def diff_lines(patch):
    """줄 댓글을 달 수 있는 새 파일의 줄 번호 (바뀐 줄과 그 앞뒤로 보이는 줄)"""
    lines, now = set(), 0
    for l in (patch or '').split('\n'):
        m = re.match(r'@@ -\d+(?:,\d+)? \+(\d+)', l)
        if m:
            now = int(m.group(1))
        elif l.startswith(('+', ' ')):
            lines.add(now)
            now += 1
    return lines


def critical_body(c, line_note=''):
    return f'''**critical: {one_line(c["title"])}**
{line_note}
- **언제:** {clean(c["when"])}
- **무엇이 잘못되나:** {clean(c["what"])}
- **고치는 방법:** {clean(c["fix"])}

<details><summary>코드에서 확인한 것</summary>

{clean(c["evidence"])}

</details>

{CRITICAL_MARKER}'''


def post_critical(gh, pr, sha, c, files, opened):
    """critical 하나를 가장 알맞은 곳에 단다. (주소, 어떻게 달았는지)"""
    path, line = c['file'], c['line']
    for t in opened:
        if t['path'] == path and abs((t['line'] or 0) - line) <= SAME_PLACE:
            return t['url'], 'open'
    if path in files:
        places = [None]
        if line in diff_lines(files[path].get('patch')):
            places.insert(0, line)
        for at in places:
            note = '' if at else f'\n`{path}` 의 {line}번째 줄 (이 PR 이 바꾸지 않은 줄이라 파일에 단다)\n'
            try:
                return gh.comment_on_code(pr, sha, path, critical_body(c, note), at), 'line' if at else 'file'
            except ApiError as e:
                print(f'::warning::{path}:{line} 에 댓글을 달지 못했다: {" ".join(str(e).split())}')
    return f'https://github.com/{gh.repo}/blob/{sha}/{urllib.parse.quote(path)}#L{line}', 'none'


def summary_body(state, sha, run_url, findings=None, posted=(), error=''):
    foot = f'<sub>커밋 {sha[:7]} · [실행 기록]({run_url})</sub>'
    head = f'{MARKER}\n<!-- claude-review-state {json.dumps(state)} -->\n'
    if findings is None:
        after = f' 지난 리뷰(커밋 {state["sha"][:7]})의 댓글은 그대로 남아 있다.' if state['reviews'] else ''
        return (f'{head}### ⚠️ Claude 리뷰를 하지 못했다\n\n{one_line(error)}\n\n'
                f'새로 push 하거나 Actions 화면에서 다시 돌리면 리뷰한다.{after}\n\n{foot}\n')
    n = len(posted)
    out = [head + (f'### 🔴 Claude 리뷰: critical {n}개' if n else '### ✅ Claude 리뷰: critical 없음'),
           clean(findings['summary'])]
    if n:
        items = []
        for i, (c, url, how) in enumerate(posted, 1):
            note = {'open': ' (이미 열린 댓글이 있다)', 'none': ' (이 PR 이 바꾼 파일이 아니라 여기에만 적는다)'}.get(how, '')
            items.append(f'{i}. [{one_line(c["title"])}]({url}) `{c["file"]}:{c["line"]}`{note}')
            if how == 'none':
                items.append(f'   - 언제: {one_line(c["when"], MAX_TEXT)}\n   - 무엇이 잘못되나: {one_line(c["what"], MAX_TEXT)}\n'
                             f'   - 고치는 방법: {one_line(c["fix"], MAX_TEXT)}')
        out.append('\n'.join(items))
    if findings['notes']:
        notes = '\n'.join(f'- `{x["file"]}:{x["line"]}` {one_line(x["text"])}' for x in findings['notes'])
        out.append(f'<details><summary>고치지 않아도 되는 것 {len(findings["notes"])}개</summary>\n\n{notes}\n\n</details>')
    out.append(foot.replace('</sub>', f' · 리뷰 {state["reviews"]}회째</sub>'))
    return '\n\n'.join(out) + '\n'


def publish(gh, pr, sha, run_url, findings, error, out):
    state = read_state(gh.comments(pr))
    if not findings:
        # 지난 상태를 그대로 두어 다음 push 때 다시 리뷰하게 한다
        body = summary_body(state, sha, run_url, error=error or '리뷰가 시간 안에 끝나지 않았거나 중간에 멈췄다')
    else:
        found = json.loads(findings)
        posted = []
        if found['critical']:
            files = {f['filename']: f for f in gh.files(pr)}
            opened = gh.open_criticals(pr)
            posted = [(c, *post_critical(gh, pr, sha, c, files, opened)) for c in found['critical']]
        state = {'reviews': state['reviews'] + 1, 'critical': len(posted), 'sha': sha}
        body = summary_body(state, sha, run_url, found, posted)
        for c, url, how in posted:
            print(f'critical {c["file"]}:{c["line"]} → {how} {url}')
    with open(out, 'w', encoding='utf-8') as f:
        f.write(body)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('plan')
    sub.add_parser('collect')
    sub.add_parser('publish').add_argument('--out', required=True)
    args = p.parse_args(argv)
    if args.cmd == 'plan':
        return plan()
    if args.cmd == 'collect':
        return collect()
    env = os.environ
    pr = load_event()['pull_request']
    publish(GitHub(env['GITHUB_TOKEN'], env['GITHUB_REPOSITORY']), pr['number'], pr['head']['sha'],
            f'https://github.com/{env["GITHUB_REPOSITORY"]}/actions/runs/{env["GITHUB_RUN_ID"]}',
            env.get('FINDINGS', ''), env.get('ERROR', ''), args.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
