import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import team_policy


class ReleaseBaselineTests(unittest.TestCase):
    def test_selects_highest_numeric_semver_and_ignores_invalid_tags(self):
        tags = ["v1.9.0", "v1.13.1", "v1.10.0", "v1.14.0-rc1", "v01.20.0", "release-v8.0.0"]
        self.assertEqual(team_policy.latest_release_tag(tags), "v1.13.1")
        self.assertEqual(team_policy.latest_release_tag(tags, before="v1.13.1"), "v1.10.0")
        self.assertEqual(team_policy.latest_release_tag(tags + ["v1.14.0", "v2.0.0"], before="v1.14.0"), "v1.13.1")

    def test_missing_base_or_invalid_ceiling_fails(self):
        for tags, before in (([], None), (["garbage"], None), (["v1.0.0"], "v1.0.0"), (["v1.0.0"], "bad")):
            with self.subTest(tags=tags, before=before), self.assertRaises(team_policy.PolicyError):
                team_policy.latest_release_tag(tags, before=before)

    def test_cli_prints_only_the_selected_tag(self):
        with mock.patch.object(team_policy, "run_git", return_value="v1.9.0\nv1.13.1\nv1.14.0"), \
             mock.patch("builtins.print") as output:
            self.assertEqual(team_policy.main(["release-base", "--before", "v1.14.0"]), 0)
        output.assert_called_once_with("v1.13.1")

    def test_forked_history_excludes_notes_already_present_in_release_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Hooks and other tests can pass Git's command-line config through
            # the environment. A fixture repository must not inherit that
            # config, credentials, signing settings, or the caller's git dir.
            git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
            git_env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
            def git(*args):
                result = subprocess.run(["git", "-C", str(root), *args], text=True, capture_output=True, env=git_env)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.strip()
            git("init", "-q")
            git("config", "user.name", "Release Fixture")
            git("config", "user.email", "release@example.invalid")
            (root / "anchor").touch()
            git("add", "anchor")
            git("commit", "-qm", "anchor")
            anchor = git("rev-parse", "HEAD")
            records = root / "docs" / "changes"
            records.mkdir(parents=True)
            (records / "published.md").write_text("published", encoding="utf8")
            git("add", "docs")
            git("commit", "-qm", "published branch")
            git("tag", "v1.13.1")
            git("checkout", "-q", "-b", "rebuilt", anchor)
            records.mkdir(parents=True, exist_ok=True)
            (records / "published.md").write_text("published", encoding="utf8")
            (records / "new.md").write_text("new", encoding="utf8")
            git("add", "docs")
            git("commit", "-qm", "rebuilt history and new feature")
            self.assertEqual(set(git("diff", "--name-only", "--diff-filter=A", "v1.13.1...HEAD").splitlines()),
                             {"docs/changes/published.md", "docs/changes/new.md"})
            def run_git(args):
                return git(*args)
            record = team_policy.ChangeRecord(Path("docs/changes/new.md"), {"status": "verified"}, {})
            with mock.patch.object(team_policy, "run_git", side_effect=run_git), \
                 mock.patch.object(team_policy, "parse_change_record", return_value=record) as parse, \
                 mock.patch.object(team_policy, "validate_change_record") as validate:
                self.assertEqual(team_policy.release_records("v1.13.1", "HEAD"), [record])
            parse.assert_called_once_with(Path("docs/changes/new.md"))
            validate.assert_called_once_with(record, required_status="verified")


if __name__ == "__main__":
    unittest.main()
