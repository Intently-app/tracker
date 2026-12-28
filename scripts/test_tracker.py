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
from hublib import closing_refs, reverted, verify_marks  # noqa: E402

HEAD = "a" * 40
MARK = "<!-- respite-verify v1 head={} issue={} verdict={} -->"


class ClosingRefs(unittest.TestCase):
    def refs(self, body):
        return closing_refs(body, "o/code")

    def test_the_keywords_and_both_forms(self):
        self.assertEqual(self.refs("Closes o/t#1, fixes #2\nRESOLVED o/t#3"), ["o/code#2", "o/t#1", "o/t#3"])

    def test_what_is_not_a_close(self):
        for body in ("Part of o/t#1", "Refs #2", "does not close #3", "won't fix o/t#4", "It won’t resolve #5",
                     "no longer closes o/t#6", "never fixes #7", "Enclosed #8, prefixes #9", "", None,
                     "Doesn't fully fix #5", "does not yet close o/t#1", "## What this fixes\n\no/t#5 stays open", "Closes\n#5"):
            self.assertEqual(self.refs(body), [], body)

    def test_a_negation_only_covers_its_own_reference(self):
        self.assertEqual(self.refs("Does not close #1.\nCloses #2"), ["o/code#2"])
        self.assertEqual(self.refs("This is not a hack, and it closes #2"), ["o/code#2"])


class Reverts(unittest.TestCase):
    def test_a_revert_takes_the_change_back_unless_it_was_reverted_too(self):
        a, b, c = ({"number": n, "mergedAt": f"2026-12-20T1{n}:00:00Z", "body": t} for n, t in
                   ((1, "Closes o/t#1"), (2, "Reverts o/code#1"), (3, "Reverts #2\n\nIt was fine")))
        self.assertEqual(reverted([a], "o/code"), set())
        self.assertEqual(reverted([b, a], "o/code"), {1})
        self.assertEqual(reverted([a, b, c], "o/code"), {2})
        self.assertEqual(reverted([a, {**b, "body": "Reverts other/repo#1"}], "o/code"), set())

    def test_git_names_the_merge_commit(self):
        a = {"number": 1, "mergedAt": "2026-12-20T11:00:00Z", "body": "Closes o/t#1", "mergeCommit": {"oid": "1a2b3c4d" * 5}}
        b = {"number": 2, "mergedAt": "2026-12-20T12:00:00Z", "mergeCommit": {"oid": "f" * 40}}
        for body in ("This reverts commit 1a2b3c4.", "Revert it\n\nThis reverts commit " + "1a2b3c4d" * 5 + ".", "This reverts #1"):
            self.assertEqual(reverted([a, {**b, "body": body}], "o/code"), {1}, body)
        self.assertEqual(reverted([a, {**b, "body": "This reverts commit 9999999."}], "o/code"), set())


class CloseMerged(unittest.TestCase):
    """One merged pull request of o/code against one issue, o/t#1."""

    def run_it(self, issue=None, pr=None, project=None, apply=True, visibility="PUBLIC", close_fails=False, more=()):
        issue = {"state": "OPEN", "labels": {"nodes": [{"name": "bug"}]}, "subIssues": {"nodes": []}, "timelineItems": {"nodes": []}, **(issue or {})}
        pr = {"number": 5, "url": "https://github.com/o/code/pull/5", "body": "Closes o/t#1", "mergedAt": "2026-12-20T10:00:00Z",
              "mergeCommit": {"oid": "b" * 40}, "headRefOid": HEAD, "baseRefName": "main", "comments": [], **(pr or {})}
        conf = {"owner": "Fa-d", "repo": "o/tracker", "projects": [{"slug": "other", "closer": "gate.sh", "issue_repo": "o/other"}, {"slug": "p", "repos": ["o/code"], "issue_repo": "o/t", **(project or {})}]}
        calls = []

        def gh(*a, **_):
            calls.append(a)
            if a[:2] == ("pr", "list"):
                return [pr, *({**pr, **x} for x in more)]
            if a[:2] == ("repo", "view"):
                return {"defaultBranchRef": {"name": "main"}}
            if a[:2] == ("api", "graphql"):
                return {"data": {"repository": {"visibility": visibility, "issue": issue}}}
            if close_fails:
                raise RuntimeError(f"gh {' '.join(a)}: HTTP 403")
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
        mark = lambda head, v, who="Fa-d": {"author": {"login": who}, "body": MARK.format(head, "o/t#1", v)}  # noqa: E731
        self.assertIn("\nVerified:", self.run_it(pr={"comments": [mark(HEAD, "PASS")]})[0][0][-1])
        for marks in ([mark("c" * 40, "PASS")], [mark(HEAD, "PASS"), mark(HEAD, "FAIL")], [mark(HEAD, "PASS", "stranger")]):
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
            "an owner's step": {"issue": {"labels": {"nodes": [{"name": "bug"}, {"name": "needs:human"}]}}},
            "another project's issue": {"pr": {"body": "Closes o/other#1"}},
            "a change that was taken back": {"more": [{"number": 6, "mergedAt": "2026-12-20T11:00:00Z", "body": "Reverts o/code#5"}]},
        }.items():
            self.assertEqual(self.run_it(**kw)[0], [], name)

    def test_an_issue_reopened_before_the_merge_is_closed(self):
        self.assertEqual(len(self.run_it(issue={"timelineItems": {"nodes": [{"createdAt": "2026-12-19T00:00:00Z"}]}})[0]), 1)

    def test_projects_that_close_their_own_are_not_read(self):
        for kw in ({"closer": "gate.sh"}, {"lifecycle": "paused"}):
            self.assertEqual(self.run_it(project=kw)[3], [])

    def test_a_failed_close_is_reported_and_fails_the_run(self):
        _, log, code, _ = self.run_it(close_fails=True)
        self.assertIn("WARN o/t#1 could not be closed (HTTP 403)", log)
        self.assertNotIn("o/code", log)  # it can be a private repo, and the log is public
        self.assertEqual(code, 1)


class MovedIssues(unittest.TestCase):
    """migrate_project.fix_prs: open PRs that name o/tracker#12, which moved to o/new#3."""
    MAP = {"https://github.com/o/tracker/issues/12": "https://github.com/o/new/issues/3"}

    def run_it(self, apply, body="Closes o/new#3", comments=(), problems=None, gh_fails=False):
        prs = [{"number": 5, "url": "https://github.com/o/code/pull/5", "body": body, "comments": [{"body": c} for c in comments]}]
        said, edits, out = [], [], io.StringIO()

        def gh(*a, **_):
            if a[:2] == ("pr", "list"):
                return prs
            if gh_fails:
                raise RuntimeError("HTTP 502")
            said.append(a[-1])
        run = lambda a, **k: edits.append(k["input"]) or mock.Mock(returncode=0)  # noqa: E731
        with mock.patch.multiple(migrate_project, gh=gh, _pace=lambda: None), \
                mock.patch.object(migrate_project.subprocess, "run", run), contextlib.redirect_stdout(out):
            migrate_project.fix_prs({"repo": "o/tracker"}, {"repos": ["o/code"]}, self.MAP, [] if problems is None else problems, apply)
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

    def test_a_comment_that_fails_is_a_problem_in_the_report_not_the_end_of_the_move(self):
        problems = []
        self.run_it(True, body="Closes o/tracker#12", problems=problems, gh_fails=True)
        self.assertEqual(len(problems), 1)
        self.assertIn("HTTP 502", problems[0])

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
