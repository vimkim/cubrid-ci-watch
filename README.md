<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/readme/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="./assets/readme/hero-light.svg">
    <img src="./assets/readme/hero-light.svg" width="100%" alt="cubrid-ci-watch: read-only CUBRID gha-ci SQLite ledger and background poller">
  </picture>
</p>

<p align="center"><strong>English</strong> · <a href="./README.ko.md">한국어</a></p>

`cubrid-ci-watch` tracks caller-identified CUBRID `gha-ci` requests in a local SQLite ledger (`watch.sqlite3`). It reads GitHub Actions metadata via `gh` and status snapshots via `cubrid-pr-status --json --history 0`, and streams ordered JSONL events downstream. It never triggers, cancels, or reruns CI and never sends notifications.

## How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/readme/how-it-works-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="./assets/readme/how-it-works-light.svg">
    <img src="./assets/readme/how-it-works-light.svg" width="100%" alt="cubrid-ci-watch architecture diagram showing cubrid-pr-status, GitHub API, systemd poller, watch.sqlite3 ledger, and JSONL event stream">
  </picture>
</p>

A single-writer poller holds `poll.lock` and polls due active requests using per-PR `1/2/4/8/16m` exponential backoff, a `10s` wakeup check, and a `48h` request deadline. For requests registered without `--run-id`, the collector checks status-context run candidates via `gh` and binds the earliest `gha-ci` run created at or after the trigger time (`binding` event with `source: "pickup"`). Once all contexts finish, or when required contexts (`build (release)`, `test_shell`, `test_sql`, `test_medium`, plus live `gh pr checks --required` when reachable) finish, it commits idempotent events into `watch.sqlite3` (WAL mode) so callers can inspect `status` or consume `events --after` and `wait --until required|terminal`.

## Quickstart

Requires Python 3.10+ (stdlib only), authenticated `gh`, and `cubrid-pr-status` on `PATH` (or via `~/my-cubrid/bin/cubrid-pr-status` or `CUBRID_CI_WATCH_SNAPSHOT`). Run `just --choose` to browse all recipes.

```sh
just install
just doctor
just status
```

For editable local development:

```sh
just install-editable
```

## Commands

### Inspect and query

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

### Register and scope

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

Without `--run-id`, the poller binds the request automatically to the earliest `gha-ci` run created at or after `--triggered-at` whose run ID appears in its status contexts.

### Poll, stream, wait, and prune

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

## Background poller service

On Linux, run the poller as a `systemd --user` service (`~/.config/systemd/user/cubrid-ci-watch.service`). Prerequisites: authenticated `gh`, `cubrid-pr-status`, `gh-pr-info` on `PATH` (checked by `just doctor`), and `loginctl enable-linger $USER` when enabling boot autostart.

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

## State and compatibility

- **State directory**: Defaults to `$XDG_STATE_HOME/cubrid-ci-watch` (`~/.local/state/cubrid-ci-watch/watch.sqlite3`). Pass `--state-dir PATH` before or after any subcommand to override.
- **Ledger and lock schema**: SQLite tables (`requests` and `events`) and `poll.lock` advisory locking are preserved for existing consumers.
- **Required vs. optional contexts**: `build (release)`, `test_shell`, `test_sql`, and `test_medium` form the stable required set, unioned with live `gh pr checks --required` when available (cached across transient errors). Optional contexts such as `test_sql_by_cci` do not block `required_complete` or `wait --until required`; `complete` still records both overall `outcome` and `required_outcome` once all tracked contexts finish.
- **JSON vs. human output**: Unfiltered `status --json` returns `{"schema_version": 1, "requests": [...]}` with all requests ordered by `id ASC` for compatibility. Human `status` and `--plain` default to `active` requests ordered newest first.
- **Run attribution**: `published_by` verifies job completion status, timestamps (`created <= start <= report <= end <= now`), `report >= triggered`, and exact `detail_url` match before attributing a check outcome.

## Configuration and exit codes

| Environment variable | Purpose |
| --- | --- |
| `XDG_STATE_HOME` | Base directory for `cubrid-ci-watch/watch.sqlite3` |
| `CUBRID_CI_WATCH_SNAPSHOT` | Override path to `cubrid-pr-status` |
| `CUBRID_CI_WATCH_GH` | Override path to `gh` |
| `CUBRID_CI_WATCH_SERVICE_NAME` | Override systemd unit name (default `cubrid-ci-watch.service`) |
| `NO_COLOR`, `FORCE_COLOR`, `TERM` | Standard terminal color controls (or pass `--no-color`) |

| Exit code | Meaning |
| --- | --- |
| `0` | Command succeeded, or `wait` observed a matching event or already-closed request. CI failures are stored in state and events, not exit codes. |
| `2` | Invalid usage, conflicting registration, unknown request ID, competing poller, storage error, or `poll --once` observation error. |
| `3` | `wait --timeout` elapsed before a matching event or closure. |

## Development and license

Run the unit and compatibility test suite and CLI smoke checks:

```sh
just test
just check
```

To regenerate the README architecture diagram, install `archify` and run `finalize` plus `export-svg.mjs` against `assets/readme/source/how-it-works.json`.

No `LICENSE` file is currently included in this repository.
