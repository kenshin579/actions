"""action_lint.py 시험. actionlint·shellcheck·yq 가 PATH 에 있어야 한다.

  python3 tests/test_action_lint.py -v
"""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts', 'pr-checks'))
import action_lint  # noqa: E402

FIXTURES = os.path.join(ROOT, 'tests', 'fixtures', 'workflows')
CALLED = '''on:
  workflow_call:
    inputs:
      dir: {type: string}
      count: {type: number, default: 1}
    secrets:
      TOKEN: {required: false}
    outputs:
      version: {value: x}
jobs: {}
'''


def run(root, *args):
    """(종료 코드, 코멘트)"""
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, 'c.md')
        with contextlib.redirect_stdout(io.StringIO()):
            code = action_lint.main(['--root', root, '--actions-dir', ROOT, '--marker', '<!-- t -->', '--out', out, *args])
        with open(out, encoding='utf-8') as f:
            return code, f.read()


class Lint(unittest.TestCase):
    def test_good(self):
        code, body = run(os.path.join(FIXTURES, 'good'))
        self.assertEqual(code, 0, body)
        self.assertTrue(body.startswith('<!-- t -->\n### ✅ Action lint 통과 (파일 1개)'), body)
        self.assertIn('가벼운 지적 1개', body)
        self.assertIn('SC2086:info', body)

    def test_bad(self):
        errors, notes = action_lint.lint(os.path.join(FIXTURES, 'bad'), ROOT)
        text = '\n'.join(f'{x["line"]}: {x["message"]}' for x in errors)
        self.assertRegex(text, r'(?m)^5: unexpected key "branch"')
        self.assertRegex(text, r'(?m)^8: job "no-such-need" needs job "nothing"')
        self.assertRegex(text, r'(?m)^12: .*SC2034:warning')  # shellcheck 의 warning 은 오류로 센다
        self.assertRegex(text, r'(?m)^14: could not read reusable workflow file for "kenshin579/actions/.github/workflows/gone.yml@main"')
        self.assertRegex(text, r'(?m)^19: input "frontnd" is not defined in "kenshin579/actions/.github/workflows/pr-test.yml@main"')
        self.assertEqual((len(errors), notes), (5, []), text)

    def test_bad_comment(self):
        code, body = run(os.path.join(FIXTURES, 'bad'), '--language', 'en')
        self.assertEqual(code, 1)
        self.assertIn('### ❌ Action lint found 5 error(s)', body)
        self.assertIn('| `bad.yml:19` |', body)
        self.assertNotIn('.kenshin579-actions', body)
        self.assertNotIn(os.path.realpath(tempfile.gettempdir()), body)
        self.assertNotRegex(body, '[가-힣]')

    def test_no_workflows(self):
        with tempfile.TemporaryDirectory() as d:
            code, body = run(d)
        self.assertEqual(code, 0)
        self.assertIn('검사할 워크플로 파일이 없다', body)


class Breaking(unittest.TestCase):
    """공용 워크플로를 바꾼 저장소를 임시로 만들어 비교한다"""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.git('init', '-q')
        self.write('a.yml', CALLED)
        self.write('own.yml', 'on: push\njobs: {}\n')
        self.commit()

    def git(self, *a):
        subprocess.run(['git', '-C', self.dir, '-c', 'user.name=t', '-c', 'user.email=t@example.com', *a], check=True)

    def path(self, name):
        return os.path.join(self.dir, action_lint.WORKFLOWS, name)

    def write(self, name, text):
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        with open(self.path(name), 'w', encoding='utf-8') as f:
            f.write(text)

    def commit(self):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'x')

    def changes(self):
        self.commit()
        return dict(action_lint.breaking(self.dir, 'HEAD^1', action_lint.TEXT['ko']))

    def test_removed(self):
        os.remove(self.path('a.yml'))
        os.remove(self.path('own.yml'))  # 공용이 아닌 워크플로는 알리지 않는다
        self.assertEqual(self.changes(), {'a.yml': ['파일이 없어졌다']})

    def test_renamed(self):
        os.rename(self.path('a.yml'), self.path('b.yml'))
        self.assertEqual(self.changes(), {'a.yml': ['이름이 `b.yml` 로 바뀌었다']})

    def test_uncallable(self):
        self.write('a.yml', 'on: [push]\njobs: {}\n')
        self.assertEqual(self.changes(), {'a.yml': ['`workflow_call` 이 없어져 부를 수 없다']})

    def test_inputs(self):
        self.write('a.yml', CALLED.replace('dir: {type: string}', 'folder: {type: string, required: true}')
                   .replace('type: number, default: 1', 'type: string, default: "1"')
                   .replace('required: false', 'required: true').replace('version:', 'tag:'))
        self.assertEqual(self.changes(), {'a.yml': [
            '입력 `dir` 이 없어졌다', '입력 `folder` 이 새로 필수가 되었다', '입력 `count` 의 타입이 바뀌었다 (number → string)',
            '시크릿 `TOKEN` 이 새로 필수가 되었다', '출력 `version` 이 없어졌다']})

    def test_safe(self):
        self.write('a.yml', CALLED.replace('dir: {type: string}', 'dir: {type: string}\n      more: {type: string}\n'
                                           '      safe: {type: string, required: true, default: x}'))
        self.write('own.yml', 'on: [push, workflow_call]\njobs: {}\n')
        self.assertEqual(self.changes(), {})

    def test_warning_only(self):
        with open(os.path.join(FIXTURES, 'good', action_lint.WORKFLOWS, 'ok.yml'), encoding='utf-8') as f:
            self.write('own.yml', f.read())
        os.remove(self.path('a.yml'))
        self.commit()
        code, body = run(self.dir, '--compare-base', 'HEAD^1')
        self.assertEqual(code, 0, body)
        self.assertIn('깨질 수 있는 변경 1개', body)
        self.assertIn("grep -rnF 'kenshin579/actions/.github/workflows/a.yml' */.github/workflows", body)


if __name__ == '__main__':
    unittest.main()
