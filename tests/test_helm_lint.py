"""helm_lint.py 시험. helm 이 PATH 에 있어야 한다.

  python3 tests/test_helm_lint.py -v
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts', 'pr-checks'))
import helm_lint  # noqa: E402

FIXTURES = os.path.join(ROOT, 'tests', 'fixtures', 'charts')
MISSING = 'chart directory is missing these dependencies'
NO_TEMPLATES = 'templates/: directory does not exist'
DEPS = '''dependencies:
  - name: web
    version: 0.1.0
    repository: file://../web
'''
CONFIGMAP = 'apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: %s\n'


class HelmLint(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def fixture(self, name):
        """예제 차트를 복사한다. 로컬에서 받아 둔 의존 차트는 빼고 처음 상태로 만든다"""
        shutil.copytree(os.path.join(FIXTURES, name), os.path.join(self.dir, name),
                        ignore=shutil.ignore_patterns('charts', 'Chart.lock'))

    def chart(self, name, extra='', template=None):
        self.write(f'{name}/Chart.yaml', f'apiVersion: v2\nname: {name}\nversion: 0.1.0\n{extra}')
        self.write(f'{name}/values.yaml', '')
        if template:
            self.write(f'{name}/templates/configmap.yaml', template)

    def write(self, path, text):
        path = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)

    def lint(self, *changed):
        """(종료 코드, 코멘트, 로그). changed 는 PR 에서 바뀐 차트 이름"""
        files = [os.path.join(self.dir, c, 'Chart.yaml') for c in changed]
        out, log = os.path.join(self.dir, 'c.md'), io.StringIO()
        with mock.patch.object(helm_lint, 'changed_files', return_value=files), \
                mock.patch.dict(os.environ), contextlib.redirect_stdout(log):
            os.environ.pop('GITHUB_STEP_SUMMARY', None)
            code = helm_lint.main(['--charts-dir', self.dir, '--marker', '<!-- t -->', '--out', out])
        with open(out, encoding='utf-8') as f:
            return code, f.read(), log.getvalue()

    def test_not_fetched(self):
        self.fixture('withdep')
        code, body, log = self.lint()
        self.assertEqual(code, 0, body)
        self.assertNotIn('의존 차트 받음', log)
        self.assertNotIn('<details>', body)  # 남은 경고가 없으면 접기 칸도 없다
        self.assertNotIn(MISSING, body)
        self.assertNotIn(NO_TEMPLATES, body)
        # 로그에는 helm 의 출력이 모두 남는다
        self.assertIn(f'{MISSING}: web', log)
        self.assertIn(f'[WARNING] {NO_TEMPLATES}', log)

    def test_fetched(self):
        self.fixture('web')
        self.fixture('withdep')
        code, body, log = self.lint('withdep')
        self.assertEqual(code, 0, body)
        self.assertIn('의존 차트 받음', log)
        self.assertNotIn('<details>', body)
        self.assertIn(f'[WARNING] {NO_TEMPLATES}', log)

    def test_fetched_but_missing(self):
        self.fixture('withdep')
        real = helm_lint.run
        # 받기는 성공했다고 하지만 charts/ 에는 아무것도 없다
        with mock.patch.object(helm_lint, 'run', side_effect=lambda c: (0, '') if c[1] == 'dependency' else real(c)):
            code, body, log = self.lint('withdep')
        self.assertEqual(code, 0, body)
        self.assertIn('의존 차트 받음', log)
        self.assertIn('경고 1개 (차트 1개', body)
        self.assertIn(f'{MISSING}: web', body)
        self.assertNotIn(NO_TEMPLATES, body)

    def test_vendored_but_missing(self):
        """의존 차트를 저장소에 넣어 두었는데 하나가 빠졌다"""
        self.chart('app', DEPS + '  - name: db\n    version: 0.1.0\n    repository: file://../db\n')
        shutil.copytree(os.path.join(FIXTURES, 'web'), os.path.join(self.dir, 'app', 'charts', 'web'))
        code, body, _ = self.lint()
        self.assertEqual(code, 0, body)
        self.assertIn('경고 1개 (차트 1개', body)
        self.assertIn(f'{MISSING}: db', body)

    def test_no_dependencies(self):
        self.chart('bare')
        code, body, _ = self.lint()
        self.assertEqual(code, 0, body)
        self.assertIn('경고 1개 (차트 1개', body)
        self.assertIn(f'| {NO_TEMPLATES} |', body)

    def test_other_warning(self):
        self.chart('app', DEPS, CONFIGMAP % 'Bad_Name')
        code, body, _ = self.lint()
        self.assertEqual(code, 0, body)
        self.assertIn('경고 1개 (차트 1개', body)
        self.assertIn('object name does not conform', body)
        self.assertNotIn(MISSING, body)

    def test_error(self):
        self.chart('app', DEPS, CONFIGMAP % '{{ .Values.a.b.c }}')
        code, body, _ = self.lint()
        self.assertEqual(code, 1, body)
        self.assertIn('### ❌ helm lint 1개 중 1개 실패', body)
        self.assertIn('nil pointer', body)

    def test_has_dependencies(self):
        for extra, want in {
            DEPS: True,
            'dependencies:\n- name: web\n': True,  # 들여 쓰지 않은 목록
            'dependencies: # 감싸는 차트\n  # 버전은 함께 올린다\n\n  - name: web\n': True,
            'dependencies: []\n': False,
            'dependencies:\nkeywords:\n  - web\n': False,
            '# dependencies:\n#   - name: web\n': False,
            '': False,
        }.items():
            with self.subTest(extra):
                self.chart('app', extra)
                self.assertEqual(helm_lint.has_dependencies(os.path.join(self.dir, 'app')), want)


if __name__ == '__main__':
    unittest.main()
