#!/usr/bin/env python3
"""Regression tests for binding an unbound request to its picked-up run.

Failure-tracker #27: requests #116 (run 45790006227) and #125 (PR #8737, run
46120560209) were registered without --run-id. The poller logged
pickup_candidate for the new run but never bound it, so every context stayed
"unbound", no complete event was emitted, and #125 closed only at the deadline.
"""

import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
HEAD = "19dd6b98d7d7b003d3e3499561fe592521ca603f"
BASE_SHA = "08f8185500f2c450a1026cdc7291da3066dae822"
BASE = "https://github.com/CUBRID/cubrid"
PR = 8737
RUN = 46120560209
OLD_RUN = 45790006227
ALL_CONTEXTS = (
    "build (debug)",
    "build (release)",
    "test_shell",
    "test_sql",
    "test_medium",
    "test_sql_by_cci",
)
JOB_NAMES = (
    "build status",
    "shell / status shell",
    "sql / status sql",
    "medium / status medium",
    "sql_by_cci / status sql_by_cci",
)


class PickupBindingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.fixture = self.root / "fixture.json"
        fake = self.root / "fake"
        fake.write_text(
            """#!/usr/bin/env python3
import json, os, sys
data = json.load(open(os.environ['FIXTURE']))
if sys.argv[0].endswith('snapshot'):
    print(json.dumps(data['snapshot']))
elif sys.argv[1:3] == ['pr', 'checks']:
    print(json.dumps(data.get('required_checks', [])))
elif '/jobs?' in sys.argv[-1]:
    print(json.dumps(data['jobs']))
else:
    run_id = sys.argv[-1].split('/')[-1]
    if run_id not in data['runs']:
        sys.stderr.write('HTTP 404\\n')
        sys.exit(1)
    print(json.dumps(data['runs'][run_id]))
"""
        )
        fake.chmod(0o755)
        (self.root / "snapshot").symlink_to(fake)
        (self.root / "gh").symlink_to(fake)
        existing_pp = os.environ.get("PYTHONPATH", "")
        pp = f"{SRC_DIR}{os.pathsep}{existing_pp}" if existing_pp else str(SRC_DIR)
        self.env = dict(
            os.environ,
            PYTHONPATH=pp,
            FIXTURE=str(self.fixture),
            CUBRID_CI_WATCH_SNAPSHOT=str(self.root / "snapshot"),
            CUBRID_CI_WATCH_GH=str(self.root / "gh"),
        )
        # Mirror #125: the /run comment at T, gha-ci run created 3 seconds later.
        self.triggered = dt.datetime.now(dt.timezone.utc).replace(
            microsecond=0
        ) - dt.timedelta(hours=2)

    def tearDown(self):
        self.tmp.cleanup()

    def at(self, **delta):
        return (self.triggered + dt.timedelta(**delta)).isoformat()

    def run_doc(self, run_id, created, attempt=1):
        return {
            "id": run_id,
            "run_attempt": attempt,
            "path": ".github/workflows/gha-ci.yml",
            "created_at": created,
            # issue_comment runs report the base branch tip, not the PR head.
            "head_sha": BASE_SHA,
            "event": "issue_comment",
        }

    def write_fixture(self, states, *, run_of=None, runs=None):
        run_of = run_of or {}
        checks = [
            {
                "name": "gha-ci: " + name,
                "current": {
                    "state": state,
                    "reported_for_sha": HEAD,
                    "detail_url": f"{BASE}/actions/runs/{run_of.get(name, RUN)}",
                    "reported_at": self.at(minutes=50),
                },
            }
            for name, state in states.items()
        ]
        jobs = [
            {
                "name": name,
                "status": "completed",
                "conclusion": "success",
                "started_at": self.at(minutes=40),
                "completed_at": self.at(minutes=55),
            }
            for name in JOB_NAMES
        ]
        if runs is None:
            runs = {str(RUN): self.run_doc(RUN, self.at(seconds=3))}
        self.fixture.write_text(
            json.dumps(
                {
                    "snapshot": {
                        "schema_version": 1,
                        "repository": "CUBRID/cubrid",
                        "complete": True,
                        "errors": [],
                        "pr": {"number": PR, "url": f"{BASE}/pull/{PR}", "head_sha": HEAD},
                        "checks": checks,
                    },
                    "runs": runs,
                    "jobs": [{"jobs": jobs}],
                    "required_checks": [
                        {"name": "gha-ci: " + n}
                        for n in ("build (release)", "test_shell", "test_sql", "test_medium")
                    ],
                }
            )
        )

    def run_cli(self, *args, expected=0):
        proc = subprocess.run(
            [sys.executable, "-m", "cubrid_ci_watch", "--state-dir", str(self.state), *args],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, expected, proc.stderr)
        return proc.stdout

    def register_unbound(self, receipt="issuecomment-7235844877"):
        args = ["register", str(PR), "--head", HEAD, "--triggered-at", self.triggered.isoformat()]
        args += ["--receipt", f"{BASE}/pull/{PR}#{receipt}"]
        for suite in ("shell", "sql", "medium", "sql_by_cci"):
            args += ["--suite", suite]
        return json.loads(self.run_cli(*args))["request_id"]

    def events(self, rid):
        out = self.run_cli("events", "--request", str(rid))
        return [json.loads(line) for line in out.splitlines() if line.strip()]

    def request(self, rid):
        return json.loads(self.run_cli("show", str(rid), "--json"))["request"]

    def test_issue_125_picked_up_completed_run_binds_and_completes_once(self):
        rid = self.register_unbound()
        self.write_fixture({name: "SUCCESS" for name in ALL_CONTEXTS})

        first = [json.loads(line) for line in self.run_cli("poll", "--once").splitlines()]
        self.assertEqual([e["kind"] for e in first], ["pickup_candidate", "binding"])
        self.assertEqual(
            first[1]["payload"], {"run_id": RUN, "attempt": 1, "source": "pickup"}
        )
        req = self.request(rid)
        self.assertEqual((req["run_id"], req["attempt"], req["phase"]), (RUN, 1, "active"))

        # The binding makes the request due immediately; the next pass completes it.
        second = [json.loads(line) for line in self.run_cli("poll", "--once").splitlines()]
        self.assertEqual([e["kind"] for e in second], ["complete"])
        self.assertEqual(second[0]["payload"]["outcome"], "success")
        req = self.request(rid)
        self.assertEqual((req["phase"], req["outcome"]), ("closed", "success"))
        self.assertTrue(all(c["attributed"] for c in req["observation"]["contexts"].values()))

        self.run_cli("poll", "--once", "--force")
        kinds = [e["kind"] for e in self.events(rid)]
        self.assertEqual(kinds.count("complete"), 1)
        self.assertEqual(kinds.count("binding"), 1)

    def test_issue_116_shell_failure_binds_and_reports_failure(self):
        rid = self.register_unbound("issuecomment-7187622368")
        states = {name: "SUCCESS" for name in ALL_CONTEXTS}
        states["test_shell"] = "FAILURE"
        self.write_fixture(states)
        self.run_cli("poll", "--once")
        self.run_cli("poll", "--once")
        events = self.events(rid)
        kinds = [e["kind"] for e in events]
        self.assertIn("binding", kinds)
        failures = [e for e in events if e["kind"] == "failure"]
        self.assertEqual([e["payload"]["context"] for e in failures], ["test_shell"])
        complete = [e for e in events if e["kind"] == "complete"]
        self.assertEqual(len(complete), 1)
        self.assertEqual(complete[0]["payload"]["outcome"], "failure")

    def test_wait_terminal_returns_complete_for_unbound_request(self):
        rid = self.register_unbound()
        self.write_fixture({name: "SUCCESS" for name in ALL_CONTEXTS})
        out = self.run_cli(
            "wait", str(rid), "--after", "0", "--until", "terminal",
            "--interval", "1", "--timeout", "20",
        )
        waited = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([e["kind"] for e in waited], ["complete"])
        self.assertEqual(waited[0]["payload"]["outcome"], "success")

    def test_statuses_from_previous_run_do_not_bind(self):
        rid = self.register_unbound()
        self.write_fixture(
            {name: "SUCCESS" for name in ALL_CONTEXTS},
            run_of={name: OLD_RUN for name in ALL_CONTEXTS},
            runs={str(OLD_RUN): self.run_doc(OLD_RUN, self.at(days=-2))},
        )
        self.run_cli("poll", "--once")
        self.run_cli("poll", "--once", "--force")
        req = self.request(rid)
        self.assertIsNone(req["run_id"])
        self.assertEqual(req["phase"], "active")
        self.assertNotIn("binding", [e["kind"] for e in self.events(rid)])

    def test_mixed_old_and_new_statuses_bind_new_run(self):
        rid = self.register_unbound()
        states = {name: "PENDING" for name in ALL_CONTEXTS}
        states["build (debug)"] = "SUCCESS"
        self.write_fixture(
            states,
            run_of={"test_sql_by_cci": OLD_RUN},
            runs={
                str(OLD_RUN): self.run_doc(OLD_RUN, self.at(days=-2)),
                str(RUN): self.run_doc(RUN, self.at(seconds=3)),
            },
        )
        self.run_cli("poll", "--once")
        req = self.request(rid)
        self.assertEqual(req["run_id"], RUN)
        self.assertEqual(req["phase"], "active")

    def test_earliest_new_run_binds_and_later_run_supersedes(self):
        rid = self.register_unbound()
        newer = RUN + 1
        self.write_fixture(
            {name: "PENDING" for name in ALL_CONTEXTS},
            run_of={"test_sql": newer},
            runs={
                str(RUN): self.run_doc(RUN, self.at(seconds=3)),
                str(newer): self.run_doc(newer, self.at(minutes=5)),
            },
        )
        self.run_cli("poll", "--once")
        self.assertEqual(self.request(rid)["run_id"], RUN)
        self.run_cli("poll", "--once")
        req = self.request(rid)
        self.assertEqual((req["phase"], req["outcome"]), ("closed", "superseded"))

    def test_run_lookup_error_keeps_request_unbound_and_reports_error(self):
        rid = self.register_unbound()
        self.write_fixture({name: "SUCCESS" for name in ALL_CONTEXTS}, runs={})
        self.run_cli("poll", "--once", expected=2)
        req = self.request(rid)
        self.assertIsNone(req["run_id"])
        self.assertTrue(req["last_error"])
        self.write_fixture({name: "SUCCESS" for name in ALL_CONTEXTS})
        self.run_cli("poll", "--once", "--force")
        self.run_cli("poll", "--once")
        self.assertEqual(self.request(rid)["outcome"], "success")


if __name__ == "__main__":
    unittest.main()
