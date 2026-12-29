<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/readme/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="./assets/readme/hero-light.svg">
    <img src="./assets/readme/hero-light.svg" width="100%" alt="cubrid-ci-watch: 읽기 전용 CUBRID gha-ci SQLite 원장 및 백그라운드 폴러">
  </picture>
</p>

<p align="center"><a href="./README.md">English</a> · <strong>한국어</strong></p>

`cubrid-ci-watch`는 호출자가 등록한 CUBRID `gha-ci` 요청을 로컬 SQLite 원장(`watch.sqlite3`)에 기록하고 추적합니다. `gh`로 GitHub Actions 메타데이터를 읽고 `cubrid-pr-status --json --history 0` 스냅샷을 수집해 순서가 보장되는 JSONL 이벤트로 내보냅니다. CI를 실행, 취소, 재실행하지 않으며 알림도 보내지 않습니다.

## 동작 방식

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/readme/how-it-works-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="./assets/readme/how-it-works-light.svg">
    <img src="./assets/readme/how-it-works-light.svg" width="100%" alt="cubrid-pr-status, GitHub API, systemd 폴러, watch.sqlite3 원장, JSONL 스트림을 보여주는 cubrid-ci-watch 아키텍처 다이어그램">
  </picture>
</p>

단일 라이터 폴러가 `poll.lock`을 잡고 PR별 `1/2/4/8/16m` 지수 백오프, `10s` 웨이크업 확인, `48h` 마감 규칙으로 활성 요청을 폴링합니다. `--run-id` 없이 등록된 요청은 상태 컨텍스트에 나타난 `gha-ci` 실행 후보를 `gh`로 검증해 트리거 시각 이후 가장 이른 실행에 자동 바인딩합니다(`source: "pickup"`인 `binding` 이벤트). 모든 컨텍스트가 끝나거나 필수 컨텍스트(`build (release)`, `test_shell`, `test_sql`, `test_medium` 및 조회 가능한 실시간 `gh pr checks --required`)가 끝나면 `watch.sqlite3`(WAL 모드)에 멱등 이벤트를 저장해 `status`, `events --after`, `wait --until required|terminal`로 소비할 수 있게 합니다.

## 빠른 시작

Python 3.10+(표준 라이브러리만 사용), 인증된 `gh`, 그리고 `PATH`상의 `cubrid-pr-status`(또는 `~/my-cubrid/bin/cubrid-pr-status`, `CUBRID_CI_WATCH_SNAPSHOT`)가 필요합니다. `just --choose`로 전체 레시피를 선택할 수 있습니다.

```sh
just install
just doctor
just status
```

수정 사항이 바로 반영되는 개발 설치:

```sh
just install-editable
```

## 명령어

### 조회와 검색

```sh
# Concise human view: poller status + active requests (newest first)
cubrid-ci-watch status
cubrid-ci-watch ls

# Filter or inspect historical requests
cubrid-ci-watch status --recent 10
cubrid-ci-watch status --pr 8514 --all
cubrid-ci-watch status --closed --outcome failure -v
cubrid-ci-watch status --plain

# Machine-readable JSON snapshot (unfiltered returns all requests for compatibility)
cubrid-ci-watch status --json
cubrid-ci-watch status --active --json

# Inspect one request in detail (contexts, attribution, latest events)
cubrid-ci-watch show 87
cubrid-ci-watch show 87 --all-events
cubrid-ci-watch show 87 --json
```

### 등록과 범위 조정

```sh
# Register a trigger receipt, optionally scoped to required suites or bound to run/attempt
cubrid-ci-watch register 1234 --head "$HEAD_SHA" --suite shell --suite sql \
  --triggered-at "$TRIGGERED_AT" --receipt "$COMMENT_URL"
cubrid-ci-watch register 1234 --head "$HEAD_SHA" --required-only \
  --triggered-at "$TRIGGERED_AT" --receipt "$COMMENT_URL"
cubrid-ci-watch register 1234 --head "$HEAD_SHA" --suite shell --suite sql \
  --triggered-at "$TRIGGERED_AT" --receipt "$COMMENT_URL" --run-id 123 --attempt 1

# Drop an optional suite from an active request so it no longer gates completion
cubrid-ci-watch drop-suite 87 --suite sql_by_cci
```

`--run-id`를 생략하면 상태 컨텍스트에 기록된 실행 ID 중 `--triggered-at` 시각 이후 가장 먼저 생성된 `gha-ci` 실행에 폴러가 자동으로 바인딩합니다.

### 폴링, 스트림, 대기, 정리

```sh
# Run the shared poller (default: 1/2/4/8/16m per-PR backoff, 48h deadline, 10s wakeup)
cubrid-ci-watch poll
cubrid-ci-watch poll --wakeup 10
cubrid-ci-watch poll --interval 900
cubrid-ci-watch poll --once
cubrid-ci-watch poll --once --force

# Replay JSONL events or block until meaningful, required-complete, or terminal events
cubrid-ci-watch events --after 42
cubrid-ci-watch events --request 87 --kind failure
cubrid-ci-watch wait 87 --after 100
cubrid-ci-watch wait 87 --after 100 --until required --timeout 3600
cubrid-ci-watch wait 87 --after 100 --until terminal --timeout 3600

# Preview or remove old closed requests (dry-run unless --yes is passed)
cubrid-ci-watch prune --older-than 30d
cubrid-ci-watch prune --older-than 30d --keep 10 --yes
```

## 백그라운드 폴러 서비스

Linux에서는 `systemd --user` 서비스(`~/.config/systemd/user/cubrid-ci-watch.service`)로 폴러를 실행합니다. 인증된 `gh`, `cubrid-pr-status`, `PATH`의 `gh-pr-info`(`just doctor`에서 확인)가 필요하며, 부팅 자동 시작을 켤 때는 `loginctl enable-linger $USER`가 필요합니다.

```sh
just install            # install or refresh cubrid-ci-watch via uv
just setup              # write and verify systemd unit (--wakeup 10, per-PR backoff)
just doctor             # verify CLI, snapshot provider, gh auth, gh-pr-info, and unit
just up                 # start cubrid-ci-watch.service
just status             # inspect service state and active tracked requests
just logs               # follow journalctl logs
just down               # stop cubrid-ci-watch.service
just restart            # restart cubrid-ci-watch.service
just serve              # run poller in the foreground
just autostart enable   # enable boot autostart (requires user linger)
just autostart disable  # disable boot autostart without stopping now
```

## 상태와 호환성

- **상태 디렉터리**: 기본 경로는 `$XDG_STATE_HOME/cubrid-ci-watch`(`~/.local/state/cubrid-ci-watch/watch.sqlite3`)입니다. 하위 명령 앞이나 뒤에 `--state-dir PATH`를 붙여 바꿀 수 있습니다.
- **원장 및 락 스키마**: 기존 소비자를 위해 SQLite 테이블(`requests`, `events`)과 `poll.lock` 잠금 방식을 유지합니다.
- **필수/선택 컨텍스트**: `build (release)`, `test_shell`, `test_sql`, `test_medium`을 기본 필수 집합으로 삼고, 조회되면 실시간 `gh pr checks --required`를 합칩니다(일시 오류 시 이전 캐시 사용). `test_sql_by_cci` 같은 선택 컨텍스트는 `required_complete`와 `wait --until required`를 막지 않으며, 모든 컨텍스트가 끝나면 `complete`에 전체 `outcome`과 `required_outcome`을 함께 기록합니다.
- **JSON과 사람용 출력**: 필터 없는 `status --json`은 호환성을 위해 `id ASC` 순서로 전체 요청을 `{"schema_version": 1, "requests": [...]}` 형태로 반환합니다. 사람용 `status`와 `--plain`은 기본으로 `active` 요청만 최신순으로 출력합니다.
- **실행 귀속 검증**: `published_by`가 작업 완료 상태, 시각 순서(`created <= start <= report <= end <= now`), `report >= triggered`, 정확한 `detail_url` 일치를 모두 확인한 뒤 결과를 귀속합니다.

## 설정과 종료 코드

| 환경 변수 | 용도 |
| --- | --- |
| `XDG_STATE_HOME` | `cubrid-ci-watch/watch.sqlite3` 기본 디렉터리 |
| `CUBRID_CI_WATCH_SNAPSHOT` | `cubrid-pr-status` 실행 파일 경로 재정의 |
| `CUBRID_CI_WATCH_GH` | `gh` 실행 파일 경로 재정의 |
| `CUBRID_CI_WATCH_SERVICE_NAME` | systemd 유닛 이름 재정의 (기본 `cubrid-ci-watch.service`) |
| `NO_COLOR`, `FORCE_COLOR`, `TERM` | 표준 터미널 색상 제어 (`--no-color`로도 비활성화) |

| 종료 코드 | 의미 |
| --- | --- |
| `0` | 명령 성공, 또는 `wait`가 조건에 맞는 이벤트나 이미 종료된 요청을 확인함. CI 실패는 종료 코드가 아니라 상태와 이벤트에 기록됨. |
| `2` | 잘못된 사용, 등록 충돌, 알 수 없는 요청 ID, 다른 폴러 실행 중, 저장소 오류, `poll --once` 관측 오류. |
| `3` | 조건에 맞는 이벤트나 종료 전에 `wait --timeout`이 만료됨. |

## 개발과 라이선스

단위 및 호환성 테스트와 CLI 스모크 체크를 실행합니다.

```sh
just test
just check
```

README 아키텍처 다이어그램을 다시 생성하려면 `archify`를 설치하고 `assets/readme/source/how-it-works.json`에 `finalize`와 `export-svg.mjs`를 실행합니다.

현재 이 저장소에는 `LICENSE` 파일이 포함되어 있지 않습니다.
