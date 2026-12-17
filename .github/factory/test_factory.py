"""Exercise the factory's trust boundaries without contacting GitHub or OpenAI."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import factory


ISSUE = {"number": 12, "title": "CLI help", "body": "Show the supported flags.",
         "state": "open", "labels": [{"name": factory.LABEL}]}


class IntakeTests(unittest.TestCase):
    def test_only_owner_can_queue(self):
        event = {"repository": {"full_name": factory.REPO}, "action": "labeled",
                 "label": {"name": factory.LABEL}, "sender": {"login": "outsider"}, "issue": ISSUE}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "event.json"
            path.write_text(json.dumps(event), encoding="utf-8")
            with patch.dict(os.environ, GITHUB_EVENT_PATH=str(path), GITHUB_REF="refs/heads/main"):
                with self.assertRaises(ValueError):
                    factory.event_issue()
                event["sender"]["login"] = factory.REPO.split("/")[0]
                path.write_text(json.dumps(event), encoding="utf-8")
                self.assertEqual(factory.event_issue(), ISSUE)

    def test_changed_or_revoked_issue(self):
        for update in ({"body": "changed"}, {"state": "closed"}, {"labels": []}):
            with self.subTest(update=update), patch.object(factory, "api", return_value=ISSUE | update):
                with self.assertRaises(ValueError):
                    factory.check_issue(ISSUE)

    def test_duplicate_and_moved_base(self):
        with patch.dict(os.environ, GITHUB_SHA="abc"):
            with patch.object(factory, "api", side_effect=[ISSUE, {"object": {"sha": "def"}}]):
                with self.assertRaisesRegex(ValueError, "advanced"):
                    factory.check_issue(ISSUE)
            for heads in (b"codex/issue-12-9-1\n", b"codex/issue-121-9-1\n"):
                with patch.object(factory, "api", side_effect=[ISSUE, {"object": {"sha": "abc"}}]), \
                        patch.object(factory, "run", return_value=heads):
                    if heads.startswith(b"codex/issue-12-"):
                        with self.assertRaisesRegex(ValueError, "already exists"):
                            factory.check_issue(ISSUE)
                    else:
                        factory.check_issue(ISSUE)

    def test_untrusted_text_stays_data(self):
        text = "Unicode tiếng Việt\n'$(echo foo)'"
        self.assertEqual(json.loads(factory.issue_text(ISSUE | {"body": text}))["body"], text)
        for hidden in ("<!-- hidden -->", "hidden\u202etext", "", "x" * 12001):
            with self.assertRaises(ValueError):
                factory.issue_text(ISSUE | {"body": hidden})


class PatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.remote = self.folder / "origin.git"
        self.repo = self.folder / "repo"
        factory.run("git", "init", "--bare", "--quiet", str(self.remote))
        factory.run("git", "init", "--quiet", "-b", "main", str(self.repo))
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.repo)
        factory.run("git", "config", "core.autocrlf", "false")
        factory.run("git", "config", "user.name", "Factory test")
        factory.run("git", "config", "user.email", "test@example.invalid")
        self.source = Path("src/main.rs")
        self.source.parent.mkdir()
        self.source.write_bytes(b"fn main() {}\n")
        factory.run("git", "add", "src")
        factory.run("git", "commit", "-qm", "base")
        self.base = factory.run("git", "rev-parse", "HEAD").decode().strip()
        self.output = self.folder / "output"
        env = patch.dict(os.environ, GITHUB_SHA=self.base, GITHUB_RUN_ID="91",
                         GITHUB_RUN_ATTEMPT="2", APP_SLUG="test-app", GITHUB_OUTPUT=str(self.output))
        env.start()
        self.addCleanup(env.stop)
        self.report = self.folder / "result.json"
        self.report.write_text(json.dumps({"status": "ready", "summary": "CLI fix",
                                          "verification": "test", "limitations": "mock"}))

    def snapshot(self):
        factory.run("git", "add", "-A")
        (self.folder / "changes.patch").write_bytes(factory.run("git", "diff", "--cached", "--binary"))
        factory.run("git", "restore", "--staged", "--worktree", "--", ".")

    def test_stage_and_publish_exact_tree_as_draft(self):
        self.source.write_bytes(b"fn main() { println!(\"hello\"); }\n")
        Path("tests").mkdir()
        Path("tests/cli.rs").write_bytes(b"#[test] fn check() {}\n")
        self.snapshot()
        factory.stage(self.folder)
        self.assertEqual(self.source.read_bytes(), b"fn main() {}\n")
        tree = factory.run("git", "write-tree").strip()
        # Rewrite the publisher's HTTPS destination to this disposable local Git remote.
        url = f"https://github.com/{factory.REPO}.git"
        factory.run("git", "config", f"url.{self.remote.as_uri()}.insteadOf", url)
        with patch.dict(os.environ, GIT_ALLOW_PROTOCOL="file"), \
                patch.object(factory, "api", return_value={"number": 42, "html_url": "mock"}) as api:
            factory.publish(ISSUE, self.folder)
        endpoint, payload = api.call_args.args
        self.assertEqual(endpoint, "pulls")
        self.assertIs(payload["draft"], True)
        self.assertEqual(payload["base"], "main")
        self.assertEqual(payload["head"], "codex/issue-12-91-2")
        self.assertIn("Closes #12", payload["body"])
        self.assertEqual(self.output.read_text().strip(), "pr=42")
        actual = factory.run("git", "-C", str(self.remote), "rev-parse", payload["head"] + "^{tree}")
        self.assertEqual(actual.strip(), tree)

    def test_reject_control_files(self):
        path = Path(".github/workflows/ci.yml")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"name: unexpected\n")
        self.snapshot()
        with self.assertRaisesRegex(ValueError, "regular Rust"):
            factory.stage(self.folder)

    def test_reject_deletion(self):
        self.source.unlink()
        self.snapshot()
        with self.assertRaisesRegex(ValueError, "regular Rust"):
            factory.stage(self.folder)

    def test_reject_blocked_or_empty(self):
        self.snapshot()
        with self.assertRaisesRegex(ValueError, "nonempty patch"):
            factory.stage(self.folder)
        self.report.write_text(self.report.read_text().replace("ready", "blocked"))
        with self.assertRaisesRegex(ValueError, "could not verify"):
            factory.stage(self.folder)
