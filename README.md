# My Actions

GitHub Actions 및 자동화 스크립트 모음 저장소입니다.

## 개요

이 저장소는 다른 저장소에서 재사용 가능한 GitHub 워크플로우와 자동화 도구를 제공합니다.

## 워크플로우

### PR Test (`pr-test.yml`)

PR 에서 단위 테스트와 타입 검사를 돌리고 결과를 PR 코멘트 하나로 남깁니다.

**특징:**
- 바뀐 쪽(백엔드·프런트)만 돌린다. 문서(`*.md`)만 바뀐 것은 돌리지 않고, `.github/workflows/` 가 바뀌면 모두 돌린다
- 하나라도 실패하면 job 이 실패한다(빨간 check)
- 코멘트는 PR 마다 하나이고 push 마다 같은 코멘트를 고친다. 단계별 결과, 실패한 테스트 이름(최대 20개), 실패한 단계의 출력 끝부분, Go 커버리지, 커밋, 실행 링크
- 같은 PR 에 새 push 가 오면 이전 실행을 취소한다
- 통합 테스트(Go 의 `integration` 빌드 태그)와 lint 는 돌리지 않는다

**돌리는 것:**

| 입력 | 명령 |
|---|---|
| `backend: go` | `go vet ./...`, `go test ./...` (Go 버전은 `go.mod`) |
| `backend: python` | `uv sync --all-extras`, `uv run pytest -q` (Python 버전은 `requires-python`) |
| `frontend: npm` | `npm ci`, `npm test`(스크립트가 있을 때), `npm run check`(없으면 `npx tsc --noEmit`) |
| `frontend: pnpm` | `pnpm install --frozen-lockfile`, `pnpm test`, `pnpm run check`(없으면 `pnpm exec tsc --noEmit`) |

저장소마다 다른 프런트 명령은 그 저장소 `package.json` 의 `test`·`check` 스크립트에 둡니다.

**입력:**

| 이름 | 기본값 | 설명 |
|---|---|---|
| `backend` | `none` | `go` · `python` · `none` |
| `backend_dir` | `backend` | `go.mod`·`pyproject.toml` 이 있는 폴더. 저장소 루트면 `.` |
| `frontend` | `none` | `npm` · `pnpm` · `none` |
| `frontend_dir` | `frontend` | `package.json` 이 있는 폴더 |
| `node_version` | `22` | Node.js 버전 |
| `pnpm_version` | `10` | `package.json` 에 `packageManager` 가 있으면 그것을 따른다 |
| `always_run` | `false` | 바뀐 파일과 상관없이 모두 돌린다 |
| `comment_key` | `pr-test` | 같은 PR 에서 여러 번 부를 때 코멘트를 나누는 이름 |
| `actions_ref` | `main` | 검사 스크립트와 코멘트 부품을 받을 이 저장소의 ref. 브랜치를 시험할 때만 바꾼다 |

**사용법** (`.github/workflows/pr-test.yml`):
```yaml
name: PR Test

on:
  pull_request:
    paths:
      - 'backend/**'
      - 'frontend/**'
      - '.github/workflows/pr-test.yml'

permissions:
  contents: read
  pull-requests: write

jobs:
  test:
    uses: kenshin579/actions/.github/workflows/pr-test.yml@main
    with:
      backend: go
      frontend: npm
```

`permissions` 의 `pull-requests: write` 가 없으면 코멘트를 달지 못합니다(검사는 그대로 돈다). 이전 실행 취소는 공용 워크플로가 하므로 부르는 쪽에 `concurrency` 를 두지 않아도 됩니다. 이 저장소의 브랜치를 시험할 때는 `@<브랜치>` 와 `actions_ref: <브랜치>` 를 함께 바꿉니다.

### Helm Lint (`helm-lint.yml`)

PR 에서 차트 폴더 아래 모든 차트를 helm lint 하고 결과를 PR 코멘트 하나로 남깁니다.

**특징:**
- `charts_dir` 아래 `Chart.yaml` 이 있는 폴더를 모두 찾는다(하위 폴더 안의 차트 포함, 차트 안의 `charts/` 는 의존 차트라 제외)
- `values_overlay` 파일이 차트 폴더에 있으면 `values.yaml` 위에 `-f` 로 더한다
- 의존 차트(`dependencies`)가 있는 차트는 그 차트가 PR 에서 바뀌었을 때만 `helm dependency update` 로 받는다. 안 바뀌었으면 받지 않고 lint 한다
- 의존 차트가 있는 차트에서 늘 나오고 고칠 것이 없는 WARNING 두 가지는 코멘트에서 뺀다: 받지 않은 의존 차트가 없다는 것(`missing these dependencies`), `templates/` 가 없다는 것. Actions 로그에는 그대로 남고, 의존 차트를 받았는데도 없으면 코멘트에 적는다
- ERROR 가 있는 차트가 하나라도 있으면 job 이 실패한다. WARNING 은 코멘트에 접어서 적고 실패로 세지 않는다

**입력:**

| 이름 | 기본값 | 설명 |
|---|---|---|
| `charts_dir` | `charts` | 차트들이 있는 폴더 |
| `values_overlay` | (없음) | 차트마다 더할 values 파일 이름 |
| `exclude` | `_deprecated` | 건너뛸 폴더 이름 (쉼표로 나눈다) |
| `helm_version` | `v4.3.3` | helm 버전 |
| `comment_key` | `helm-lint` | 코멘트를 나누는 이름 |
| `actions_ref` | `main` | 검사 스크립트와 코멘트 부품을 받을 ref |

**사용법** (`.github/workflows/helm-lint.yml`):
```yaml
name: Helm Lint

on:
  pull_request:
    paths:
      - 'charts/**'
      - '.github/workflows/helm-lint.yml'

permissions:
  contents: read
  pull-requests: write

jobs:
  lint:
    uses: kenshin579/actions/.github/workflows/helm-lint.yml@main
    with:
      values_overlay: values-prod.yaml
```

### Action Lint (`action-lint.yml`)

PR 에서 `.github/workflows` 의 파일을 [actionlint](https://github.com/rhysd/actionlint) 로 검사하고 결과를 PR 코멘트 하나로 남깁니다. 배포·이미지 빌드처럼 PR 에서 돌지 않는 워크플로의 실수를 머지 전에 잡습니다.

**특징:**
- 파일 자체: 없는 항목 이름, 없는 job·step, action 의 입력 이름, `run` 의 셸 스크립트(shellcheck)를 본다
- 부르는 쪽: `kenshin579/actions/.github/workflows/…@main` 으로 부르는 파일이 있는지, 입력·시크릿 이름과 타입이 맞는지 본다(actionlint 만으로는 다른 저장소의 파일을 확인하지 않는다). `main` 이 아닌 ref 는 확인하지 않는다
- 불리는 쪽(`compare_interface: true`): 공용 워크플로의 지워진 파일·입력·시크릿·출력, 바뀐 입력 타입, 새 필수 항목을 base 와 비교해 알린다. 이 저장소에서만 켠다
- 오류가 있으면 job 이 실패한다. shellcheck 의 info·style 과 불리는 쪽 경고는 코멘트에만 적고 실패로 세지 않는다
- `github.event.pull_request.nmber` 같은 이벤트 값의 오타와 틀린 시크릿 값은 잡지 못한다

**입력:**

| 이름 | 기본값 | 설명 |
|---|---|---|
| `language` | `ko` | 코멘트의 언어 (`ko`, `en`). actionlint 메시지는 원문 그대로다 |
| `compare_interface` | `false` | 공용 워크플로를 바꿔 부르는 저장소가 깨질 수 있는지 본다 |
| `actionlint_version` | `1.7.12` | actionlint 버전 |
| `comment_key` | `action-lint` | 코멘트를 나누는 이름 |
| `actions_ref` | `main` | 검사 스크립트와 코멘트 부품을 받을 ref |

**사용법** (`.github/workflows/action-lint.yml`):
```yaml
name: Action Lint

on:
  pull_request:
    paths:
      - '.github/**'

# 공용 워크플로도 action-lint-… 그룹으로 이전 실행을 취소한다. 같은 이름을 쓰면 서로 막으므로 다르게 둔다
concurrency:
  group: action-lint-caller-${{ github.event.pull_request.number }}
  cancel-in-progress: true

permissions:
  contents: read
  pull-requests: write

jobs:
  lint:
    uses: kenshin579/actions/.github/workflows/action-lint.yml@main
```

### Claude Review (`claude-review.yml`)

PR 을 Claude 가 읽고 critical 문제만 골라 그 코드 줄에 댓글로 답니다. 나머지는 요약 코멘트에 접어 둡니다.

**특징:**
- 리뷰하고 댓글을 다는 일은 모두 프롬프트 스킬 [`plugins/pr-review/skills/review/SKILL.md`](plugins/pr-review/skills/review/SKILL.md) 가 한다. 무엇이 critical 인지, 댓글을 어떤 모양으로 쓸지 바꾸려면 이 파일만 고친다
- critical 은 머지하면 사용자가 실제로 손해를 보는 문제다: 틀린 값, 기능 멈춤, 데이터가 사라짐, 권한·시크릿, 되돌리기 어려운 일이 뜻과 다르게 실행됨, 바깥이 흔들릴 때 크게 깨짐
- PR 이 열릴 때 한 번 리뷰하고, critical 이 나왔으면 다음 push 때 한 번 더 한다. 그 뒤에는 Actions 화면에서 다시 돌릴 때만 한다
- critical 이 있어도, 리뷰를 하지 못해도 check 는 실패하지 않는다. 하지 못한 이유는 PR 코멘트에 남긴다
- 건너뛰는 PR: 글·그림·잠금 파일만 바뀐 것, draft, fork, 토큰이 없는 저장소. 글이어도 AI 가 그대로 따르는 것(`SKILL.md`, `plugins/`·`.claude/`·`.agents/` 아래의 `.md`)은 리뷰한다
- 댓글은 한국어로 단다. 저장소의 `CLAUDE.md` 가 PR 글을 영어로 쓰라고 하면 영어로 단다
- 댓글은 `github-actions[bot]` 이름으로 달린다. 저장소에 Claude 앱을 설치하지 않아도 된다

**입력:**

| 이름 | 기본값 | 설명 |
|---|---|---|
| `model` | `claude-opus-5-6` | 리뷰할 모델 |
| `runner` | `ubuntu-slim` | 리뷰를 돌릴 러너 |
| `actions_ref` | `main` | 리뷰 스킬을 받을 이 저장소의 ref. 브랜치를 시험할 때만 바꾼다 |

**필요한 Secrets:**
- `CLAUDE_CODE_OAUTH_TOKEN`: `claude setup-token` 으로 만든 토큰(1년). 쓴 만큼 그 계정의 구독 한도에서 빠진다

토큰을 새로 만들면 이 워크플로를 부르는 저장소 모두에 다시 넣는다. 붙여 넣은 값은 화면에 보이지 않는다.
```bash
{ # 묶어 두어야 한꺼번에 붙여 넣어도 다음 줄이 토큰으로 읽히지 않는다
read -rs TOKEN
for r in $(gh repo list --no-archived --source -L 300 --json nameWithOwner --jq '.[].nameWithOwner'); do
  gh api "repos/$r/contents/.github/workflows" --jq '.[].name' 2>/dev/null | grep -q 'claude-review\.yml$' || continue
  printf %s "$TOKEN" | gh secret set CLAUDE_CODE_OAUTH_TOKEN -R "$r" && echo "$r"
done
}
```

**사용법** (`.github/workflows/claude-review.yml`):
```yaml
name: Claude Review

on:
  pull_request:
    types: [opened, reopened, ready_for_review, synchronize]

permissions:
  contents: read
  pull-requests: write

jobs:
  review:
    uses: kenshin579/actions/.github/workflows/claude-review.yml@main
    secrets:
      CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

로컬에서 돌려 보려면 저장소 폴더에서 `claude -p "/pr-review:review base=<커밋>" --plugin-dir <이 저장소>/plugins/pr-review` 를 부릅니다. `pr=<번호>` 를 주지 않으면 GitHub 에 쓰지 않고 결과만 보여 줍니다.

### PR Comment (`.github/actions/pr-comment`)

숨은 표시(`<!-- 이름 -->`)로 찾은 PR 코멘트 하나를 고쳐 쓰고, 없으면 새로 다는 composite action 입니다. 위 세 워크플로가 씁니다. 봇이 단 코멘트만 고치고, fork PR 처럼 권한이 없으면 경고만 내고 실패하지 않습니다.

```yaml
- uses: kenshin579/actions/.github/actions/pr-comment@main
  with:
    marker: '<!-- my-check -->'
    body-file: ${{ runner.temp }}/comment.md
```

검사 스크립트는 `scripts/pr-checks/` 에 있고(표준 라이브러리만 쓰는 Python), `self-test.yml` 이 `tests/fixtures/` 의 예제로 PR Test·Helm Lint·PR Comment 를 PR 마다 돌려 봅니다. Action Lint 는 `self-action-lint.yml` 이 이 저장소의 워크플로와 `tests/test_action_lint.py` 로 시험합니다.

### Label Merge Conflict (`label-merge-conflict.yml`)

PR에 충돌이 발생하면 자동으로 라벨을 추가합니다.

**라벨:**
- 충돌 발생 시: `PR: needs rebase`
- 충돌 해결 시: `PR: ready to ship`

**사용법:**
```yaml
jobs:
  label-conflict:
    uses: kenshin579/actions/.github/workflows/label-merge-conflict.yml@main
    secrets: inherit
```

### Release (`release.yml`)

수동으로 Tag 생성 및 GitHub Release를 생성합니다.

**특징:**
- Semantic Versioning (major/minor/patch)
- 변경사항 없으면 자동 스킵
- GitHub Release 자동 생성 (release notes 포함)

**입력:**
- `version_type`: 버전 증가 타입 (`patch`, `minor`, `major`)
- `tag_prefix`: 태그 접두사 (기본값: `v`)
- `create_release`: GitHub Release 생성 여부 (기본값: `true`)

**출력:**
- `new_version`: 생성된 새 버전
- `previous_version`: 이전 버전
- `has_changes`: 변경사항 존재 여부

**사용법:**
```yaml
name: Create Release
on:
  workflow_dispatch:
    inputs:
      version_type:
        type: choice
        options: [patch, minor, major]
        default: 'minor'

jobs:
  release:
    uses: kenshin579/actions/.github/workflows/release.yml@main
    with:
      version_type: ${{ inputs.version_type }}
    secrets: inherit
```

### Docker Publish (`docker-publish.yml`)

Docker 이미지를 빌드하고 레지스트리에 push합니다.

**특징:**
- Multi-platform 빌드 지원 (amd64, arm64). 러너와 같은 아키텍처만 빌드하면 에뮬레이션을 쓰지 않음
- 정식 버전은 `X.Y.Z`, `X.Y`, `latest` 태그를 붙이고, 프리릴리스(`X.Y.Z-rc.N`)는 그 태그 하나만 붙임
- 이미지별 GHA 캐시

**입력:**
- `image_name`: Docker 이미지 이름 (필수)
- `version`: 버전 (`v1.2.3`, `1.2.3`, `1.2.3-rc.1`). 비우면 `latest`만 push
- `platforms`: 빌드 플랫폼 (기본값: `linux/amd64,linux/arm64`)
- `registry`: Docker 레지스트리 (기본값: `docker.io`)
- `runner`: 빌드할 러너 라벨 (기본값: `ubuntu-latest`). arm64만 빌드하면 `ubuntu-24.04-arm`이 빠름. self-hosted 러너는 호출하는 repo에 등록된 것을 씀
- `context`: 빌드할 폴더 (기본값: `.`)
- `build_args`: 빌드 인자, 한 줄에 `KEY=VALUE` 하나

**필요한 Secrets:**
- `DOCKER_USERNAME`: Docker 레지스트리 사용자명
- `DOCKER_PASSWORD`: Docker 레지스트리 비밀번호

**사용법:**
```yaml
name: Docker Build & Push
on:
  workflow_dispatch:
    inputs:
      version:
        required: true

jobs:
  backend:
    uses: kenshin579/actions/.github/workflows/docker-publish.yml@main
    with:
      image_name: my-app-be
      version: ${{ inputs.version }}
      context: ./backend
      platforms: linux/arm64
      runner: ubuntu-24.04-arm
      build_args: |
        VERSION=${{ inputs.version }}
        COMMIT=${{ github.sha }}
    secrets:
      DOCKER_USERNAME: ${{ secrets.DOCKER_USERNAME }}
      DOCKER_PASSWORD: ${{ secrets.DOCKER_PASSWORD }}
```

### PyPI Publish (`pypi-publish.yml`)

Tag push 시 Python 패키지를 PyPI에 publish합니다.

**특징:**
- 테스트 실행 후 publish (선택)
- setuptools-scm 버전 관리
- GitHub Release에 dist 파일 첨부

**입력:**
- `python_version`: Python 버전 (기본값: `3.12`)
- `run_tests`: 테스트 실행 여부 (기본값: `true`)
- `test_command`: 테스트 명령어 (기본값: `pytest`)
- `create_release`: GitHub Release 생성 여부 (기본값: `true`)

**필요한 Secrets:**
- `PYPI_API_TOKEN`: PyPI API 토큰

**사용법:**
```yaml
name: Publish to PyPI
on:
  push:
    tags: ['v*.*.*']

jobs:
  publish:
    uses: kenshin579/actions/.github/workflows/pypi-publish.yml@main
    with:
      python_version: '3.12'
      run_tests: true
      test_command: 'pytest -v'
    secrets:
      PYPI_API_TOKEN: ${{ secrets.PYPI_API_TOKEN }}
```

## 스크립트

### Weekly Todo Report (`scripts/weekly-todo-report/`)

OpenAI Agents SDK와 GitHub MCP를 활용한 주간 업무 보고서 자동 생성 도구입니다.

**특징:**
- GitHub PR/이슈 데이터 자동 수집
- 토요일~금요일 주간 범위 (KST 기준)
- 마크다운 보고서 생성
- Docker 지원

**필수 환경변수:**
- `OPENAI_BASE_URL`: OpenAI 호환 API 엔드포인트
- `OPENAI_API_KEY`: API 키
- `GITHUB_PERSONAL_ACCESS_TOKEN`: GitHub 토큰

**실행:**
```bash
cd scripts/weekly-todo-report
source .venv/bin/activate
python main.py
```

자세한 내용은 [DOCKER_README.md](scripts/weekly-todo-report/DOCKER_README.md)를 참조하세요.

## 라이선스

MIT License
