# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository Overview

GitHub Actions 및 자동화 스크립트 모음 저장소. 재사용 가능한 GitHub 워크플로우와 주간 보고서 생성 도구를 포함.

## Architecture

### GitHub Workflows (`.github/workflows/`)

재사용 가능한 워크플로우 (`workflow_call` 트리거):

**PR 검사** (결과를 PR 코멘트 하나로 남기고 실패하면 빨간 check):
- **pr-test.yml**: 바뀐 쪽만 단위 테스트·타입 검사 (Go·Python(uv) 백엔드, npm·pnpm 프런트)
- **helm-lint.yml**: 차트 폴더 전체 helm lint, 의존 차트는 바뀐 차트만 받음
- **action-lint.yml**: 워크플로 파일을 actionlint 로 검사하고, `kenshin579/actions/…@main` 호출이 맞는지도 본다. `compare_interface` 를 켜면(이 저장소만) 공용 워크플로를 바꿔 부르는 저장소가 깨질 수 있는지 경고한다
- 셋 다 `actions_ref` 로 이 저장소를 `.kenshin579-actions` 에 받아 `scripts/pr-checks/*.py` 와 `.github/actions/pr-comment`(composite)를 쓴다. 재사용 워크플로 안의 `./` 는 부르는 저장소를 가리키기 때문이다
- **self-test.yml**: 이 저장소 PR 에서 `tests/fixtures/` 예제로 pr-test·helm-lint 를 돌려 본다 (예제를 일부러 깨뜨려 실패 코멘트도 확인한다)
- **self-action-lint.yml**: 이 저장소 PR 에서 action-lint 를 돌리고 `tests/test_action_lint.py` 로 스크립트를 시험한다. 틀린 예제는 `tests/fixtures/workflows/bad` 에 있다
- 로컬 확인: `python3 tests/test_action_lint.py`(actionlint·shellcheck·yq 필요), `PR_CHECKS_DIR=/tmp/prc python3 scripts/pr-checks/pr_checks.py run --id x --title x --parse gotest --cwd tests/fixtures/app/backend -- go test -json ./...`, `python3 scripts/pr-checks/helm_lint.py --charts-dir tests/fixtures/charts --overlay values-extra.yaml --marker '<!-- t -->' --out /tmp/c.md`

**PR 리뷰** (critical 만 코드 줄에 댓글, 나머지는 요약 코멘트 하나. check 는 실패시키지 않는다):
- **claude-review.yml**: job 둘로 나뉜다. `review` 는 읽기 권한만 가지고 `anthropics/claude-code-action` 으로 리뷰 스킬을 돌려 JSON 을 내고, `comment` 가 댓글을 단다. Claude 에게 쓰기 권한을 주지 않으려고 나눴으니 합치지 않는다
- 스킬은 `plugins/pr-review/skills/review/`(`SKILL.md`, 결과 모양 `findings.schema.json`), 리뷰할지 정하기·댓글 달기는 `scripts/claude-review/claude_review.py`
- 몇 번 리뷰했는지는 요약 코멘트의 숨은 표시 `<!-- claude-review-state … -->` 에 둔다. critical 댓글은 `<!-- claude-review-critical -->` 로 끝난다
- **self-claude-review.yml**: 이 저장소 PR 을 PR 커밋의 스킬·스크립트로 리뷰한다. 로컬 확인: `python3 tests/test_claude_review.py -v`

**PR 자동화**:
- **label-merge-conflict.yml**: PR 충돌 감지 시 자동 라벨링
- **code-review.yml**: Qodo PR Agent를 활용한 자동 코드 리뷰 (DeepSeek 모델 사용)

**릴리스 자동화**:
- **release.yml**: Semantic versioning 기반 태그 생성 및 GitHub Release
- **docker-publish.yml**: Multi-platform Docker 이미지 빌드 및 레지스트리 푸시
- **pypi-publish.yml**: Python 패키지 PyPI 배포 (테스트 실행 옵션 포함)

### Weekly Report Script (`scripts/weekly-todo-report/`)

OpenAI Agents SDK + GitHub MCP를 활용한 주간 보고서 자동 생성 도구.

**핵심 컴포넌트**:
- `main.py`: 에이전트 빌드 및 보고서 생성 진입점
- `.prompts/*.md`: YAML 헤더에 GitHub 정보(owner, repos)를 포함한 프롬프트 템플릿
- `run.sh`: 환경변수 설정 및 실행 스크립트

**주요 특징**:
- 토요일~금요일 주간 범위 자동 계산 (KST 기준)
- GitHub MCP 서버를 Docker로 read-only 모드 실행
- 프롬프트 파일에서 대상 저장소 목록 자동 추출

## Commands

### Weekly Report Script

```bash
# 디렉토리 이동
cd scripts/weekly-todo-report

# 가상환경 설정
python -m venv .venv
source .venv/bin/activate
pip install -e .

# 실행 (환경변수 필요)
export OPENAI_BASE_URL=<your-endpoint>
export OPENAI_API_KEY=<your-key>
export GITHUB_PERSONAL_ACCESS_TOKEN=<your-token>
python main.py

# 또는 run.sh 사용 (환경변수 자동 설정)
./run.sh
```

### 테스트

```bash
cd scripts/weekly-todo-report
pytest test_this_week_range.py -v
```

## Commit Message Convention

커밋 메시지는 한국어로 작성. 형식: `[이슈번호 또는 브랜치]: <설명>`

```
[#3000] 주식 가격 조회 API 구현
[chores] 의존성 업데이트
```

타입: `feat`, `fix`, `docs`, `style`, `refactor`, `test`, `chore`

브랜치 명명: `feat/#이슈번호-간략한설명`, `fix/#이슈번호-간략한설명`
