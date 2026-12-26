"""Exercise real Git trees without touching the checkout, refs, credentials or user's home."""
from pathlib import Path
from contextlib import redirect_stdout
from io import StringIO
import os
import tempfile
import unittest
from unittest.mock import patch

import sync


def edit(tree, changes):
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        sync.git("read-tree", tree, env=env)
        for name, body in changes.items():
            if body is None:
                sync.git("update-index", "--force-remove", name, env=env)
            else:
                sync.put(env, name, body)
        return sync.git("write-tree", env=env)


class Publication(unittest.TestCase):
    def response(self, sha="tested", draft=True):
        return dict(state="open", draft=draft, base={"ref":sync.TARGET},
                    head={"sha":sha, "ref":"bot", "repo":{"full_name":sync.REPO}})

    @patch("sync.time.sleep")
    def test_eventual_consistency(self, sleep):
        replies = [self.response("old"), self.response(draft=False), self.response()]
        with patch("sync.api", side_effect=replies), patch("sync.remote", return_value="tested"):
            self.assertEqual(sync.confirm(1, "bot", "tested", True), replies[-1])
        self.assertEqual(sleep.call_count, 2)

    @patch("sync.time.sleep")
    def test_stale_or_unexpected_pr_never_passes(self, sleep):
        with patch("sync.api", return_value=self.response("old")), self.assertRaises(RuntimeError):
            sync.confirm(1, "bot", "tested", True)
        with patch("sync.api", return_value=self.response()), patch("sync.remote", return_value="other"):
            with self.assertRaises(RuntimeError):
                sync.confirm(1, "bot", "tested", True)
        bad = dict(self.response(), auto_merge={"enabled":True})
        with patch("sync.api", return_value=bad), self.assertRaises(RuntimeError):
            sync.confirm(1, "bot", "tested", True)


class Trees(unittest.TestCase):
    def setUp(self):
        self.start = sync.INITIAL
        self.base = sync.oid(sync.BASE)

    def test_ignore_other_plugins(self):
        other = edit(self.start, {"third_party/example/plugin.json": b"{}"})
        self.assertEqual(sync.merge_tree(self.base, self.start, other), (None, []))

    def test_scoped_changes_and_pin(self):
        old = edit(self.start, {"pstack/old-example": b"original\n"})
        local = edit(self.base, {"pstack/old-example": b"original\n",
                                 "pstack/local-example": b"mine\n"})
        tip = edit(old, {"pstack/old-example": None, "pstack/example": b"new\n",
                         "harness/pstack/example": b"companion\n", "elsewhere/example": b"ignore"})
        tree, problems = sync.merge_tree(local, old, tip)
        self.assertFalse(problems)
        self.assertEqual(set(sync.changed(local, tree)), {sync.PIN, "pstack/example",
                                                         "pstack/old-example", "harness/pstack/example"})
        self.assertEqual(sync.git("show", tree + ":" + sync.PIN), tip)
        self.assertFalse(sync.changed(self.base, tree, "pstack/codex"))
        self.assertEqual(sync.merge_tree(tree, tip, tip), (None, []))

    def test_overlapping_edit(self):
        path = "pstack/merge-example"
        old = edit(self.start, {path: b"before\n"})
        local = edit(self.base, {path: b"local\n"})
        tip = edit(old, {path: b"upstream\n"})
        tree, problems = sync.merge_tree(local, old, tip)
        self.assertIn(path, problems)
        self.assertEqual(sync.changed(local, tree), [sync.NOTICE])
        self.assertEqual(sync.git("show", tree + ":" + path), "local")

    def test_protected_namespace(self):
        path = "pstack/codex/agents/pstack-writer.toml"
        tree, problems = sync.merge_tree(self.base, self.start, edit(self.start, {path:b"replacement\n"}))
        self.assertIn(path, problems)
        self.assertEqual(sync.changed(self.base, tree), [sync.NOTICE])

    def test_regression(self):
        # Deliberately broken input must not receive a green check.
        broken = edit(self.base, {"pstack/skills/poteto-mode/SKILL.md": b"invalid frontmatter\n"})
        with redirect_stdout(StringIO()):
            self.assertEqual(sync.verify(broken), "failed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
