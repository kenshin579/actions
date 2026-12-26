"""claude_review.py 시험. GitHub 를 부르지 않는다.

  python3 tests/test_claude_review.py -v
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts', 'claude-review'))
import claude_review as cr  # noqa: E402

SHA = 'a' * 40
PATCH = '@@ -10,4 +10,5 @@ func x()\n ctx10\n-old\n+new11\n+new12\n ctx13\n ctx14\n@@ -40,2 +41,2 @@\n ctx41\n+new42\n\\ No newline at end of file'


def critical(file='a.go', line=11, **kw):
    return {'file': file, 'line': line, 'title': '배당이 두 번 더해진다', 'when': '같은 날 두 번 돌면', 'what': '합계가 두 배가 된다',
            'evidence': 'a.go:11 에서 더한다', 'fix': '날짜로 한 번만 더한다', **kw}


def found(*criticals, notes=()):
    return json.dumps({'summary': '배당 합계를 더한다.', 'critical': list(criticals), 'notes': list(notes)})


def bot_comment(state, login=cr.BOT, kind='Bot'):
    return {'user': {'login': login, 'type': kind}, 'body': f'{cr.MARKER}\n<!-- claude-review-state {json.dumps(state)} -->\n본문'}


class FakeGitHub:
    repo = 'o/r'

    def __init__(self, comments=(), reject=()):
        self._comments, self.reject, self.posted = list(comments), reject, []

    def comments(self, pr):
        return self._comments

    def files(self, pr):
        return [{'filename': 'a.go', 'patch': PATCH}, {'filename': 'big.go'}]

    def comment_on_code(self, pr, sha, path, body, line=None):
        if ('line' if line else 'file') in self.reject:
            raise cr.ApiError(422, 'line must be part of the diff')
        self.posted.append((path, line, body))
        return f'https://github.com/o/r/pull/{pr}#discussion_r{len(self.posted)}'


def publish(gh, findings, error=''):
    with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
        out = os.path.join(d, 'c.md')
        cr.publish(gh, 7, SHA, 'https://run', findings, error, out)
        with open(out, encoding='utf-8') as f:
            return f.read()


def state_of(body):
    return cr.read_state([{'user': {'login': cr.BOT, 'type': 'Bot'}, 'body': body}])


class Plan(unittest.TestCase):
    PR = {'draft': False, 'head': {'repo': {'full_name': 'o/r'}}}
    NEW = {'reviews': 0, 'critical': 0, 'sha': ''}

    def why(self, pr=None, files=('a.go',), state=None, token=True, attempt=1):
        return cr.why_skip({**self.PR, **(pr or {})}, 'o/r', files, state or self.NEW, token, attempt)

    def test_first_review(self):
        self.assertIsNone(self.why())

    def test_skip(self):
        self.assertIn('fork', self.why(pr={'head': {'repo': {'full_name': 'x/r'}}}))
        self.assertIn('fork', self.why(pr={'head': {'repo': None}}))  # 지워진 fork
        self.assertIn('draft', self.why(pr={'draft': True}))
        self.assertIn('CLAUDE_CODE_OAUTH_TOKEN', self.why(token=False))

    def test_files(self):
        self.assertIn('글·그림', self.why(files=['README.md', 'docs/그림.PNG', 'frontend/package-lock.json', 'go.sum']))
        for f in ('a.go', 'package.json', '.github/workflows/x.yml', 'mygo.sum', 'x.md.go'):
            self.assertIsNone(self.why(files=['README.md', f]), f)

    def test_second_review_only_after_critical(self):
        self.assertIn('critical 이 없었다', self.why(state={'reviews': 1, 'critical': 0, 'sha': SHA}))
        self.assertIsNone(self.why(state={'reviews': 1, 'critical': 2, 'sha': SHA}))
        self.assertIn('이미 2번', self.why(state={'reviews': 2, 'critical': 1, 'sha': SHA}))

    def test_rerun_by_hand(self):
        self.assertIsNone(self.why(state={'reviews': 2, 'critical': 0, 'sha': SHA}, attempt=2))
        self.assertIn('글·그림', self.why(files=['a.md'], attempt=2))

    def test_state_only_from_our_bot(self):
        state = {'reviews': 1, 'critical': 2, 'sha': SHA}
        self.assertEqual(cr.read_state([bot_comment(state)]), state)
        self.assertEqual(cr.read_state([bot_comment(state, login='someone', kind='User')]), self.NEW)
        self.assertEqual(cr.read_state([bot_comment(state, login='other[bot]')]), self.NEW)
        self.assertEqual(cr.read_state([{'user': None, 'body': None}]), self.NEW)

    def test_plan_in_repo(self):
        with tempfile.TemporaryDirectory() as d:
            def git(*a):
                return subprocess.run(['git', '-C', d, '-c', 'user.name=t', '-c', 'user.email=t@t', *a],
                                      check=True, capture_output=True, text=True).stdout.strip()

            def commit(name):
                with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
                    f.write(name)
                git('add', '-A')
                git('commit', '-qm', name)
                return git('rev-parse', 'HEAD')
            git('init', '-qb', 'main')
            start = commit('first.go')
            main = commit('main-only.go')
            git('checkout', '-qb', 'pr', start)
            head = commit('새 파일.go')
            event, output = os.path.join(d, '.git', 'event'), os.path.join(d, '.git', 'output')
            with open(event, 'w', encoding='utf-8') as f:
                json.dump({'pull_request': {'number': 7, 'title': '제목', 'body': None, 'draft': False, 'base': {'sha': main},
                                            'head': {'sha': head, 'repo': {'full_name': 'o/r'}}}}, f)
            env = {'GITHUB_EVENT_PATH': event, 'GITHUB_OUTPUT': output, 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_TOKEN': 't',
                   'HAS_TOKEN': 'true', 'GITHUB_RUN_ATTEMPT': '1'}
            cwd, log = os.getcwd(), io.StringIO()
            os.chdir(d)
            try:
                with mock.patch.dict(os.environ, env), mock.patch.object(cr.GitHub, 'comments', return_value=[]), \
                        contextlib.redirect_stdout(log):
                    self.assertEqual(cr.main(['plan']), 0)
            finally:
                os.chdir(cwd)
            self.assertIn('파일 1개', log.getvalue())
            with open(output, encoding='utf-8') as f:
                got = dict(l.rstrip('\n').split('=', 1) for l in f)
            self.assertEqual((got['run'], got['base']), ('true', start))
            self.assertEqual(json.loads(got['schema'])['required'], ['summary', 'critical', 'notes'])
            with open(os.path.join(d, cr.INFO_FILE), encoding='utf-8') as f:
                self.assertEqual(f.read(), '# 제목\n\n\n')


class Collect(unittest.TestCase):
    def collect(self, findings, messages):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as log:
            run, out = os.path.join(d, 'run.json'), os.path.join(d, 'out')
            if messages is not None:
                with open(run, 'w', encoding='utf-8') as f:
                    json.dump(messages, f)
            with mock.patch.dict(os.environ, {'FINDINGS': findings, 'EXECUTION_FILE': run, 'GITHUB_OUTPUT': out}):
                cr.collect()
            with open(out, encoding='utf-8') as f:
                return f.read(), log.getvalue()

    def test_ok(self):
        out, log = self.collect('{"critical":[]}', [{'type': 'assistant', 'text': '비밀'}, {
            'type': 'result', 'duration_ms': 34000, 'num_turns': 9, 'total_cost_usd': 0.791, 'permission_denials': []}])
        self.assertEqual(out, 'findings={"critical":[]}\nerror=\n')
        self.assertIn('34초, 9턴, API 가격으로 $0.79', log)
        self.assertNotIn('비밀', log)

    def test_errors(self):
        out, _ = self.collect('', [{'type': 'result', 'is_error': True, 'subtype': 'success', 'result': 'usage limit\nreached'}])
        self.assertEqual(out, 'findings=\nerror=usage limit reached\n')
        out, _ = self.collect('', [{'type': 'result', 'is_error': False, 'subtype': 'error_max_turns', 'result': '대화 내용'}])
        self.assertIn('error=error_max_turns\n', out)
        out, _ = self.collect('', None)
        self.assertIn('error=Claude 가 결과를 내지 못했다\n', out)


class Publish(unittest.TestCase):
    def test_diff_lines(self):
        self.assertEqual(cr.diff_lines(PATCH), {10, 11, 12, 13, 14, 41, 42})
        self.assertEqual(cr.diff_lines(None), set())

    def test_no_critical(self):
        gh = FakeGitHub()
        body = publish(gh, found(notes=[{'file': 'b.go', 'line': 3, 'text': '느리다'}]))
        self.assertTrue(body.startswith(cr.MARKER), body)
        self.assertIn('### ✅ Claude 리뷰: critical 없음', body)
        self.assertIn('고치지 않아도 되는 것 1개', body)
        self.assertIn('- `b.go:3` 느리다', body)
        self.assertEqual(gh.posted, [])
        self.assertEqual(state_of(body), {'reviews': 1, 'critical': 0, 'sha': SHA})

    def test_places(self):
        """바뀐 줄은 줄에, 안 바뀐 줄과 patch 가 없는 큰 파일은 파일에, PR 에 없는 파일은 요약에만 단다"""
        gh = FakeGitHub()
        body = publish(gh, found(critical(line=12), critical(line=90), critical('big.go', 5), critical('안 바뀜.go', 9)))
        self.assertEqual([(p, l) for p, l, _ in gh.posted], [('a.go', 12), ('a.go', None), ('big.go', None)])
        self.assertIn('**critical: 배당이 두 번 더해진다**', gh.posted[0][2])
        self.assertTrue(gh.posted[0][2].endswith(cr.CRITICAL_MARKER))
        self.assertIn('`a.go` 의 90번째 줄', gh.posted[1][2])
        self.assertIn('### 🔴 Claude 리뷰: critical 4개', body)
        self.assertIn('1. [배당이 두 번 더해진다](https://github.com/o/r/pull/7#discussion_r1) `a.go:12`\n', body)
        self.assertIn(f'(https://github.com/o/r/blob/{SHA}/%EC%95%88%20%EB%B0%94%EB%80%9C.go#L9) `안 바뀜.go:9` (이 PR 이 바꾼 파일이', body)
        self.assertIn('   - 언제: 같은 날 두 번 돌면', body)
        self.assertEqual(state_of(body)['critical'], 4)

    def test_rejected_by_github(self):
        gh = FakeGitHub(reject=('line',))
        publish(gh, found(critical()))
        self.assertEqual([(p, l) for p, l, _ in gh.posted], [('a.go', None)])
        gh = FakeGitHub(reject=('line', 'file'))
        body = publish(gh, found(critical()))
        self.assertEqual(gh.posted, [])
        self.assertIn('   - 고치는 방법: 날짜로 한 번만 더한다', body)

    def test_second_review(self):
        """지난 리뷰의 댓글과 가까운 곳이어도 새 문제는 빠뜨리지 않고 단다"""
        gh = FakeGitHub([bot_comment({'reviews': 1, 'critical': 1, 'sha': 'b' * 40})])
        body = publish(gh, found(critical(line=11), critical(line=12)))
        self.assertEqual([l for _, l, _ in gh.posted], [11, 12])
        self.assertIn('리뷰 2회째', body)
        self.assertEqual(state_of(body), {'reviews': 2, 'critical': 2, 'sha': SHA})

    def test_read_again_when_github_is_down(self):
        for errors, ok in (([502, 0], True), ([502, 502, 502], False), ([404], False)):
            gh, answers = cr.GitHub('t', 'o/r'), [*(cr.ApiError(e, 'x') for e in errors), [{'id': 1}]]
            with mock.patch.object(gh, 'call', side_effect=answers) as call, mock.patch.object(cr.time, 'sleep'):
                if ok:
                    self.assertEqual(gh.comments(7), [{'id': 1}])
                else:
                    self.assertRaises(cr.ApiError, gh.comments, 7)
                self.assertEqual(call.call_count, len(errors) + ok)

    def test_failure_keeps_state(self):
        old = {'reviews': 1, 'critical': 2, 'sha': 'b' * 40}
        body = publish(FakeGitHub([bot_comment(old)]), '', 'usage limit reached')
        self.assertIn('### ⚠️ Claude 리뷰를 하지 못했다\n\nusage limit reached', body)
        self.assertIn('지난 리뷰(커밋 bbbbbbb)', body)
        self.assertEqual(state_of(body), old)
        body = publish(FakeGitHub(), '')
        self.assertIn('시간 안에 끝나지 않았거나', body)
        self.assertEqual(state_of(body)['reviews'], 0)

    def test_clean(self):
        self.assertEqual(cr.clean('@frank `@types/node` a@b.c'), '@\u200bfrank `@types/node` a@b.c')
        self.assertEqual(cr.clean('<!-- claude-review-state {} -->'), '&lt;!-- claude-review-state {} -->')
        self.assertEqual(len(cr.clean('가' * 5000)), cr.MAX_TEXT + 1)


if __name__ == '__main__':
    unittest.main()
