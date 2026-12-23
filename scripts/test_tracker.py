#!/usr/bin/env python3
"""Tests for the tracker scripts, without network: python3 -m unittest discover -s scripts"""
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boards  # noqa: E402
import migrate_project  # noqa: E402
from hublib import closing_refs, verify_marks  # noqa: E402

HEAD = "a" * 40
MARK = "<!-- respite-verify v1 head={} issue={} verdict={} -->"


class ClosingRefs(unittest.TestCase):
    def refs(self, body):
        return closing_refs(body, "o/code")

    def test_the_keywords_and_both_forms(self):
        self.assertEqual(self.refs("Closes o/t#1, fixes #2\nRESOLVED o/t#3"), ["o/code#2", "o/t#1", "o/t#3"])

    def test_what_is_not_a_close(self):
        for body in ("Part of o/t#1", "Refs #2", "does not close #3", "won't fix o/t#4", "It won’t resolve #5",
                     "no longer closes o/t#6", "never fixes #7", "Enclosed #8, prefixes #9", "", None):
            self.assertEqual(self.refs(body), [], body)

    def test_a_negation_only_covers_its_own_reference(self):
        self.assertEqual(self.refs("Does not close #1.\nCloses #2"), ["o/code#2"])


class CloseMerged(unittest.TestCase):
    """One merged pull request of o/code against one issue, o/t#1."""

    def run_it(self, issue=None, pr=None, project=None, apply=True, visibility="PUBLIC", close_fails=False):
        issue = {"state": "OPEN", "subIssues": {"nodes": []}, "timelineItems": {"nodes": []}, **(issue or {})}
        pr = {"url": "https://github.com/o/code/pull/5", "body": "Closes o/t#1", "mergedAt": "2026-12-20T10:00:00Z",
              "mergeCommit": {"oid": "b" * 40}, "headRefOid": HEAD, "baseRefName": "main", "comments": [], **(pr or {})}
        conf = {"repo": "o/tracker", "projects": [{"slug": "p", "repos": ["o/code"], "issue_repo": "o/t", **(project or {})}]}
        calls = []

        def gh(*a, **_):
            calls.append(a)
            if a[:2] == ("pr", "list"):
                return [pr]
            if a[:2] == ("repo", "view"):
                return {"defaultBranchRef": {"name": "main"}}
            if a[:2] == ("api", "graphql"):
                return {"data": {"repository": {"visibility": visibility, "issue": issue}}}
            if close_fails:
                raise RuntimeError("gh issue close: HTTP 403")
        out, code = io.StringIO(), 0
        with mock.patch.object(boards, "gh", gh), contextlib.redirect_stdout(out):
            try:
                boards.cmd_close_merged(conf, 2, apply)
            except SystemExit as e:
                code = e.code
        closes = [a for a in calls if a[:2] == ("issue", "close")]
        return closes, out.getvalue(), code, calls

    def test_it_closes_the_issue_and_says_which_merge(self):
        closes, log, _, _ = self.run_it()
        self.assertEqual(closes[0][2:5], ("1", "-R", "o/t"))
        self.assertIn("https://github.com/o/code/pull/5 (commit bbbbbbb on main of o/code)", closes[0][-1])
        self.assertIn("closed o/t#1", log.splitlines())
        self.assertNotIn("Verified:", closes[0][-1])  # so close-audit asks for a check

    def test_a_verifier_pass_for_the_merged_head_is_named(self):
        mark = lambda head, v: {"body": MARK.format(head, "o/t#1", v)}  # noqa: E731
        self.assertIn("\nVerified:", self.run_it(pr={"comments": [mark(HEAD, "PASS")]})[0][0][-1])
        for marks in ([mark("c" * 40, "PASS")], [mark(HEAD, "PASS"), mark(HEAD, "FAIL")]):
            self.assertNotIn("Verified:", self.run_it(pr={"comments": marks})[0][0][-1])

    def test_a_dry_run_closes_nothing(self):
        closes, log, _, _ = self.run_it(apply=False)
        self.assertEqual(closes, [])
        self.assertIn("would: close o/t#1", log)

    def test_what_it_leaves_open(self):
        reopened = {"timelineItems": {"nodes": [{"createdAt": "2026-12-21T00:00:00Z"}]}}
        for name, kw in {
            "already closed": {"issue": {"state": "CLOSED"}},
            "reopened after the merge": {"issue": reopened},
            "a parent with open sub-issues": {"issue": {"subIssues": {"nodes": [{"state": "CLOSED"}, {"state": "OPEN"}]}}},
            "merged into another branch": {"pr": {"baseRefName": "feat/stack"}},
            "an issue of a repo outside the registry": {"pr": {"body": "Closes other/repo#1"}},
            "a private project's PR and a public issue": {"project": {"private": True}},
        }.items():
            self.assertEqual(self.run_it(**kw)[0], [], name)

    def test_an_issue_reopened_before_the_merge_is_closed(self):
        self.assertEqual(len(self.run_it(issue={"timelineItems": {"nodes": [{"createdAt": "2026-12-19T00:00:00Z"}]}})[0]), 1)

    def test_projects_that_close_their_own_are_not_read(self):
        for kw in ({"closer": "gate.sh"}, {"lifecycle": "paused"}):
            self.assertEqual(self.run_it(project=kw)[3], [])

    def test_a_failed_close_is_reported_and_fails_the_run(self):
        _, log, code, _ = self.run_it(close_fails=True)
        self.assertIn("WARN o/t#1 could not be closed", log)
        self.assertEqual(code, 1)


class MovedIssues(unittest.TestCase):
    """migrate_project.fix_prs: open PRs that name o/tracker#12, which moved to o/new#3."""
    MAP = {"https://github.com/o/tracker/issues/12": "https://github.com/o/new/issues/3"}

    def run_it(self, apply, body="Closes o/new#3", comments=()):
        prs = [{"number": 5, "url": "https://github.com/o/code/pull/5", "body": body, "comments": [{"body": c} for c in comments]}]
        said, edits, out = [], [], io.StringIO()
        gh = lambda *a, **_: prs if a[:2] == ("pr", "list") else said.append(a[-1])  # noqa: E731
        run = lambda a, **k: edits.append(k["input"]) or mock.Mock(returncode=0)  # noqa: E731
        with mock.patch.multiple(migrate_project, gh=gh, _pace=lambda: None), \
                mock.patch.object(migrate_project.subprocess, "run", run), contextlib.redirect_stdout(out):
            migrate_project.fix_prs({"repo": "o/tracker"}, {"repos": ["o/code"]}, self.MAP, [], apply)
        return said, edits, out.getvalue()

    def test_a_report_for_the_old_reference_is_found_after_github_rewrote_the_description(self):
        comments = [MARK.format(HEAD, "o/tracker#12", "PASS")]
        said, edits, log = self.run_it(False, comments=comments)
        self.assertIn("would: verify again: https://github.com/o/code/pull/5", log)
        self.assertEqual((said, edits), ([], []))
        said, edits, _ = self.run_it(True, comments=comments)
        self.assertEqual((len(said), edits), (1, []))
        self.assertIn("o/tracker#12 -> o/new#3", said[0])
        self.assertIn("has to run again", said[0])
        self.assertEqual(self.run_it(True, comments=[*comments, said[0]])[0], [], "told once, also with --resume")

    def test_a_pr_verified_again_since_the_move_is_left_alone(self):
        comments = [MARK.format(HEAD, "o/tracker#12", "PASS"), MARK.format(HEAD, "o/new#3", "PASS")]
        self.assertEqual(self.run_it(True, comments=comments), ([], [], ""))

    def test_an_old_reference_in_the_description_is_rewritten(self):
        said, edits, _ = self.run_it(True, body="Closes o/tracker#12, see o/tracker#120")
        self.assertEqual(edits, ["Closes o/new#3, see o/tracker#120"])
        self.assertNotIn("verifier", said[0])

    def test_other_reports_are_left_alone(self):
        self.assertEqual(self.run_it(True, comments=[MARK.format(HEAD, "o/tracker#120", "PASS")])[0], [])


class Registry(unittest.TestCase):
    def test_every_project_with_code_says_who_closes_its_issues_or_is_closed_nightly(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "projects.json")) as f:
            by = {p["slug"]: p.get("closer") for p in json.load(f)["projects"]}
        self.assertEqual((by["respite"], by["qiraat"], by["hisab"]), ("gate.sh", "close-issues.yml", None))


class Marks(unittest.TestCase):
    def test_only_the_exact_marker_counts(self):
        good = MARK.format(HEAD, "o/t#1", "PASS")
        self.assertEqual(verify_marks([{"body": f"x\n{good}\ny"}, {"body": None}, {"body": "verdict=PASS for o/t#1"}]),
                         [(HEAD, "o/t#1", "PASS")])


if __name__ == "__main__":
    unittest.main()
