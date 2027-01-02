"""Attacks on the review credit, each beside the honest case that looks most like it."""
import io
import json
import re
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tests")]
import reciprocity
from test_ledger import FIRST, full_review, submission

UNCHECKED, REPORT = "What you did not check", "Supporting report"
OLD, OPENED = "2020-01-01T00:00:00Z", "2026-12-01T12:00:00Z"  # test_ledger opens every review at the second time
ACCOUNTS = {name: OLD for name in ("alice", "bob", "carol", "dave")}
PASS = ("2026-11-30T12:00:00Z", "bob")  # a passed pre-check of a repository of bob's, a day before


def pass_report(owner, at="2026-11-30T12:00:00Z", result="pass", **user):
    """The comment that the pre-check leaves, as .github/workflows/precheck.yml writes it."""
    return {"user": {"login": "github-actions[bot]", "type": "Bot", **user}, "created_at": at,
            "body": f"**Pre-check: {result}**\n\nNotes:\n- files: 5\n\nChecked: https://github.com/{owner}/work, default branch, commit `{'a' * 40}`."}


def labelled(item, *names):
    return {**item, "labels": item["labels"] + [{"name": name} for name in names]}


def without_pass(item, *names):
    return {**item, "labels": [{"name": "submission"}, *({"name": name} for name in names)]}


def repository(item, address):
    return {**item, "body": f"### Repository URL\n\n{address}\n\n### What it claims to do\n\nIt works."}


def states(rows, accounts=ACCOUNTS, passed=None):
    return {number: row["state"] for number, row in reciprocity.judge(rows, None, accounts, passed).items()}


def credit(rows, author="alice", accounts=ACCOUNTS, passed=None):
    return reciprocity.ledger(rows, None, accounts, passed)[author]


def report(rows, accounts=ACCOUNTS, passed=None):
    return reciprocity.report(rows, None, accounts, passed)


def told(rows, **known):
    return {row["number"]: row["text"] for row in report(rows, **known)["tell"]}


class OwnRepositoryTests(unittest.TestCase):
    """Somebody submits a repository from one account and reviews it from the account that owns it."""
    def rows(self, address):
        return [repository(submission(1, "bob"), address), submission(2, "carol"), submission(3, "alice"), submission(4, "alice"), full_review(5, "alice", 1)]

    def test_the_owner_of_the_repository_earns_nothing(self):
        for address in ("https://github.com/alice/work", "https://github.com/ALICE/work", "github.com/Alice/work.git", "<https://www.github.com/alice/work/tree/main>"):
            with self.subTest(address=address):
                rows = self.rows(address)
                self.assertEqual((credit(rows)["reviews_given"], credit(rows)["eligible_submissions"]), (0, [3]))
                self.assertIn("You own the submitted repository. Only a review of someone else's repository counts.", told(rows)[5])

    def test_a_name_that_only_looks_alike_is_somebody_else(self):
        for address in ("https://github.com/alice-2/work", "https://github.com/bob/alice", "https://github.com/alic/e", ""):
            with self.subTest(address=address):
                self.assertEqual(credit(self.rows(address))["eligible_submissions"], [3, 4])

    def test_no_label_helps_the_owner(self):
        rows = self.rows("https://github.com/alice/work")
        self.assertEqual(states(rows[:-1] + [labelled(rows[-1], "review-cleared")]), {5: "missing"})

    LATER = "2026-12-01T12:00:01Z"

    def test_changing_the_address_afterwards_does_not_hide_the_owner(self):
        """bob submits alice's repository, lets it pass, and changes the address before or after alice reviews it."""
        for address in ("", "https://github.com/bob/does-not-exist", "https://github.com/bob/another"):
            for names in (("precheck-failed",), ("precheck-pending",), ("precheck-passed",)):
                with self.subTest(address=address, labels=names):
                    rows = self.rows(address)
                    rows[0] = {**rows[0], "labels": [{"name": name} for name in ("submission", *names)]}
                    for passes in ([(PASS[0], "alice")], [(PASS[0], "alice"), PASS], [(None, "alice")], [(None, "alice"), PASS], [(self.LATER, "alice"), (self.LATER, "bob")]):
                        self.assertEqual((states(rows, passed={1: passes}), credit(rows, passed={1: passes})["eligible_submissions"]), ({5: "missing"}, [3]))
                        self.assertIn("This submission named a repository of yours when you opened this review, or before.", told(rows, passed={1: passes})[5])

    def test_an_author_cannot_turn_an_honest_review_into_one_of_the_reviewers_own(self):
        """alice reviews bob's repository. Afterwards bob puts a repository of alice's there, and it passes as well."""
        rows = self.rows("https://github.com/alice/work")
        for passes in ([PASS], [PASS, (self.LATER, "alice")]):
            self.assertEqual(credit(rows, passed={1: passes})["eligible_submissions"], [3, 4])
        # While GitHub does not answer, nothing is said about it.
        self.assertEqual(report(rows, passed={}), {"tell": [], "hold": [], "decided": [], "unread": [5]})

    def test_a_flood_of_comments_hides_nothing_and_costs_an_earlier_review_nothing(self):
        rows = self.rows("https://github.com/bob/work")
        for end, state in ((PASS[0], "held"), (self.LATER, "counts")):
            self.assertEqual(states(rows, passed={1: [PASS, (end, reciprocity.MORE)]}), {5: state})
        self.assertEqual(states(rows, passed={1: [(PASS[0], "alice"), (PASS[0], reciprocity.MORE)]}), {5: "missing"})
        for end in (PASS[0], self.LATER):
            self.assertEqual(states(self.rows("https://github.com/alice/work"), passed={1: [(end, reciprocity.MORE)]}), {5: "missing"})

    def test_a_reading_that_ended_early_is_no_owner(self):
        """The mark for unread comments is an empty name, and so is the author of an issue whose account is gone."""
        ghosts = [{**submission(number, "x"), "user": None} for number in (2, 3)]
        self.assertEqual(credit([submission(1, "bob"), *ghosts], "", passed={1: [PASS, (self.LATER, reciprocity.MORE)]})["eligible_submissions"], [2])

    def test_a_review_that_counts_by_the_labels_alone_is_named_until_github_answers(self):
        rows = self.rows("https://github.com/bob/work")
        self.assertEqual((credit(rows, passed={})["eligible_submissions"], report(rows, passed={})["unread"]), ([3, 4], [5]))
        self.assertEqual(report(rows, passed={1: [PASS]})["unread"], [])

    def test_nobody_owes_a_review_that_could_not_count(self):
        rows = self.rows("https://github.com/alice/work")
        other = self.rows("https://github.com/bob/work")
        self.assertEqual(credit([other[0], *other[2:4]], passed={1: [(PASS[0], "alice"), PASS]})["eligible_submissions"], [3, 4])
        self.assertEqual(credit([rows[0], *rows[2:4]])["eligible_submissions"], [3, 4])
        self.assertEqual(credit([repository(rows[0], "https://github.com/bob/work"), *rows[2:4]])["eligible_submissions"], [3])


class DummySubmissionTests(unittest.TestCase):
    """A throwaway account opens something broken or closed, only so that another account can review it."""
    WAITING = [submission(2, "carol"), submission(3, "alice"), submission(4, "alice")]

    def closed(self, when):
        return {**submission(1, "bob"), "state": "closed", "closed_at": when}

    def test_comments_without_end_are_no_pass(self):
        """1,000 comments on a submission that never passed: no more are read, so whether it passed is not known."""
        review, before, after = full_review(5, "alice", 1), "2026-12-01T11:00:00Z", "2026-12-01T12:05:00Z"
        for names in ((), ("precheck-failed",), ("precheck-pending",)):
            rows = [without_pass(submission(1, "bob"), *names), *self.WAITING, review]
            for at in (before, OPENED, after, None):
                with self.subTest(labels=names, last_comment=at):
                    passed = {1: [(at, reciprocity.MORE)]}
                    self.assertEqual((states(rows, passed=passed), credit(rows, passed=passed)["eligible_submissions"]), ({5: "held"}, [3]))
                    asked = report(rows, passed=passed)
                    self.assertEqual(([row["number"] for row in asked["hold"]], asked["tell"]), ([5], []))
                    self.assertIn("too many comments to see whether it has passed the automatic pre-check", asked["hold"][0]["text"])
                    cleared = [*rows[:-1], labelled(review, "review-cleared")]
                    self.assertEqual(credit(cleared, passed=passed)["eligible_submissions"], [3, 4])
        # An honest review of a submission that did pass loses nothing by comments that came after it.
        for first, passes in ((without_pass(submission(1, "bob"), "precheck-failed"), [PASS]), (submission(1, "bob"), [PASS]), (submission(1, "bob"), [])):
            rows = [first, *self.WAITING, review]
            self.assertEqual(credit(rows, passed={1: [*passes, (after, reciprocity.MORE)]})["eligible_submissions"], [3, 4])
            self.assertEqual(states(rows, passed={1: [*passes, (before, reciprocity.MORE)]}), {5: "held"})

    def test_a_submission_that_never_passed_earns_nothing(self):
        for names in ((), ("precheck-failed",), ("precheck-pending",)):
            with self.subTest(labels=names):
                rows = [without_pass(submission(1, "bob"), *names), *self.WAITING, full_review(5, "alice", 1)]
                self.assertEqual(states(rows, passed={1: []}), {5: "missing"})
                self.assertEqual(credit(rows, passed={1: []})["eligible_submissions"], [3])
                self.assertRegex(told(rows, passed={1: []})[5], "has not passed the automatic pre-check. The review counts by itself once it has.$")
                self.assertEqual(credit([submission(1, "bob"), *rows[1:]])["eligible_submissions"], [3, 4])  # and then it does

    def test_an_author_cannot_take_the_credit_back(self):
        rows = [without_pass(submission(1, "bob"), "precheck-failed"), *self.WAITING, full_review(5, "alice", 1)]
        self.assertEqual(credit(rows, passed={1: [PASS]})["eligible_submissions"], [3, 4])                   # it fails a later check
        self.assertEqual(credit([self.closed("2026-12-01T12:00:01Z"), *rows[1:]])["eligible_submissions"], [3, 4])  # it is closed later

    def test_a_submission_closed_before_the_review_earns_nothing(self):
        for when in ("2026-12-01T11:59:59Z", "2020-01-01T00:00:00Z", None, "yesterday"):
            with self.subTest(closed_at=when):
                rows = [self.closed(when), *self.WAITING, full_review(5, "alice", 1)]
                self.assertEqual(credit(rows)["eligible_submissions"], [3])
                self.assertRegex(told(rows)[5], "already closed when you opened this review. The review counts if the author opens that submission again.$")
        self.assertEqual(states([self.closed(OPENED), full_review(5, "alice", 1)]), {5: "counts"})            # closed in the same second
        self.assertEqual(states([submission(1, "bob"), full_review(5, "alice", 1)]), {5: "counts"})           # opened again

    def test_nobody_owes_a_review_of_what_has_not_passed(self):
        own = [submission(3, "alice"), submission(4, "alice")]
        for names in ((), ("precheck-failed",), ("precheck-pending",)):
            self.assertEqual(credit([without_pass(submission(1, "bob"), *names), *own])["eligible_submissions"], [3, 4])
        self.assertEqual(credit([submission(1, "bob"), *own])["eligible_submissions"], [3])


class RubberStampTests(unittest.TestCase):
    def test_a_stamp_in_any_box_earns_nothing_and_the_comment_says_how_long(self):
        for label, least in ((FIRST, 14), (UNCHECKED, 8), (REPORT, 14)):
            for text in ("ok", ".", "good", "n/a", "LGTM", "None.", "All good!", "+1", "\U0001f44d" * 40, "-" * 400, "\u200b" * 400, "a b c d e f g", "x" * (least - 1)):
                with self.subTest(label=label, text=text[:20]):
                    rows = [submission(1, "bob"), full_review(5, "alice", 1, **{label: text})]
                    self.assertEqual(states(rows), {5: "missing"})
                    self.assertIn(f'The box "{label}" is too short. It needs at least {least} letters or digits: ', told(rows)[5])

    def test_what_github_does_not_show_is_no_text(self):
        for hidden in ("<!-- " + "a" * 50 + " -->", "ok <!-- " + "a" * 50, "<!--\n" + "a\n" * 50 + "-->", "<!-- a -->b<!-- " + "a" * 50 + "-->"):
            with self.subTest(hidden=hidden[:30]):
                for label in (FIRST, UNCHECKED, REPORT):
                    self.assertEqual(states([submission(1, "bob"), full_review(5, "alice", 1, **{label: hidden})]), {5: "missing"})
        self.assertEqual(states([submission(1, "bob"), full_review(5, "alice", 1, **{FIRST: "<!-- notes -->Supported, README.md line 4.<!-- more -->"})]), {5: "counts"})
        self.assertIn(f'The box "{FIRST}" is empty.', told([submission(1, "bob"), full_review(5, "alice", 1, **{FIRST: "<!-- aaaaaaaaaaaaaaaaaaaa -->"})])[5])

    def test_a_short_honest_review_is_welcome(self):
        for boxes in ({FIRST: "Claim 1: supported, README.md line 4"}, {FIRST: "Claim 1: not supported"}, {UNCHECKED: "Security"}, {UNCHECKED: "I did not run it"},
                      {UNCHECKED: "not tried"}, {REPORT: "I read the README."}, {REPORT: "https://example.org/r"}, {FIRST: "x" * 14, UNCHECKED: "x" * 8, REPORT: "x" * 14},
                      {FIRST: "\u041f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e, README"}):
            with self.subTest(boxes=boxes):
                self.assertEqual(states([submission(1, "bob"), full_review(5, "alice", 1, **boxes)]), {5: "counts"})

    def test_the_examples_in_the_comments_are_long_enough(self):
        for label, (least, example) in reciprocity.SHORTEST.items():
            for quoted in re.findall(r'"(.+?)"', example):
                self.assertGreaterEqual(sum(map(str.isalnum, quoted)), least, label)


class NewAccountTests(unittest.TestCase):
    ROWS = [submission(1, "bob"), submission(2, "carol"), submission(3, "alice"), submission(4, "alice"), full_review(5, "alice", 1)]

    def test_an_account_younger_than_fourteen_days_waits(self):
        for made, state in (("2026-12-01T12:00:00Z", "held"), ("2026-11-17T12:00:01Z", "held"), ("2026-11-17T12:00:00Z", "counts"), (OLD, "counts"),
                            ("2027-01-01T00:00:00Z", "held"), (None, "held"), ("", "held"), ("soon", "held"), (1234, "held")):
            with self.subTest(made=made):
                accounts = {"alice": made}
                self.assertEqual(states(self.ROWS, accounts), {5: state})
                self.assertEqual(credit(self.ROWS, accounts=accounts)["eligible_submissions"], [3, 4] if state == "counts" else [3])
                self.assertEqual([row["number"] for row in report(self.ROWS, accounts)["hold"]], [5] if state == "held" else [])
        self.assertIn("less than 14 days old", report(self.ROWS, {"alice": OPENED})["hold"][0]["text"])

    def test_waiting_does_not_end_by_itself(self):
        """The age counts on the day of the review, so an account cannot sit it out."""
        late = [*self.ROWS[:-1], {**self.ROWS[-1], "updated_at": "2030-01-01T00:00:00Z"}]
        self.assertEqual(states(late, {"alice": "2026-11-30T00:00:00Z"}), {5: "held"})

    def test_an_account_nobody_answered_about_earns_nothing_and_is_not_labelled(self):
        for accounts in (None, {}, {"bob": OLD}):
            found = report(self.ROWS, accounts)
            self.assertEqual(credit(self.ROWS, accounts=accounts)["eligible_submissions"], [3])
            self.assertEqual((found["tell"], found["hold"], found["unread"]), ([], [], [5]))

    def test_a_review_without_a_time_waits(self):
        self.assertEqual(states([*self.ROWS[:-1], {**self.ROWS[-1], "created_at": None}]), {5: "held"})


class PairTests(unittest.TestCase):
    PAIR = [submission(1, "alice"), submission(2, "bob"), full_review(3, "alice", 2), full_review(4, "bob", 1), submission(5, "alice"), submission(6, "bob")]

    def test_of_two_who_review_each_other_only_the_later_waits(self):
        self.assertEqual(states(self.PAIR), {3: "counts", 4: "held"})
        self.assertEqual(states(self.PAIR[::-1]), {3: "counts", 4: "held"})        # GitHub lists the newest first
        self.assertEqual([credit(self.PAIR, name)["eligible_submissions"] for name in ("alice", "bob")], [[1, 5], [2]])
        held = report(self.PAIR)["hold"]
        self.assertEqual([row["number"] for row in held], [4])
        self.assertIn("You and the author of submission 1 have reviewed each other's work, and yours is the later review.", held[0]["text"])

    def test_a_review_in_return_takes_no_credit_away(self):
        """Before and after bob reviews alice back, in one run after the other, alice has the same places."""
        before = [row for row in self.PAIR if row["number"] != 4]
        self.assertEqual(credit(before)["eligible_submissions"], credit(self.PAIR)["eligible_submissions"])
        many = [*self.PAIR, full_review(7, "bob", 5), full_review(8, "bob", 1)]
        self.assertEqual(states(many), {3: "counts", 4: "held", 7: "held", 8: "held"})
        self.assertEqual(credit(many)["eligible_submissions"], [1, 5])

    def test_what_comes_after_the_first_review_in_return_waits_on_both_sides(self):
        rows = [*self.PAIR[:3], submission(4, "bob"), full_review(5, "alice", 4), full_review(6, "bob", 1), submission(7, "bob"), full_review(8, "alice", 7)]
        self.assertEqual(states(rows), {3: "counts", 5: "counts", 6: "held", 8: "held"})

    def test_if_the_earlier_review_falls_away_the_other_is_no_pair_any_more(self):
        later, ruled_out = self.PAIR[3], labelled(self.PAIR[2], "review-disqualified")
        self.assertEqual(states([*self.PAIR[:2], later]), {4: "counts"})                                  # deleted
        self.assertEqual(states([*self.PAIR[:2], ruled_out, later]), {3: "disqualified", 4: "counts"})
        # If it has the label already, a maintainer decides, or takes the label off.
        waiting = labelled(later, "needs-maintainer-check")
        self.assertEqual(states([*self.PAIR[:2], ruled_out, waiting]), {3: "disqualified", 4: "held"})
        self.assertEqual(states([*self.PAIR[:2], ruled_out, labelled(waiting, "review-cleared")]), {3: "disqualified", 4: "counts"})

    def test_an_earlier_review_that_waits_or_is_cleared_still_makes_the_other_one_later(self):
        for name, state in (("needs-maintainer-check", "held"), ("review-cleared", "counts")):
            self.assertEqual(states([*self.PAIR[:2], labelled(self.PAIR[2], name), self.PAIR[3]]), {3: state, 4: "held"})

    def test_an_empty_review_opened_early_does_not_become_the_earlier_one(self):
        """bob opens number 2 early and points it, after alice's review, at a submission that alice opened later."""
        rows = [submission(1, "bob"), full_review(2, "bob", 5), full_review(4, "alice", 1), submission(5, "alice")]
        self.assertEqual(states(rows), {2: "held", 4: "counts"})
        both = {**full_review(5, "alice", 1), "labels": [{"name": "review"}, {"name": "submission"}, {"name": "precheck-passed"}]}
        self.assertEqual(states([rows[0], rows[1], both]), {2: "counts", 5: "held"})                       # the same place: the lower number is first

    def test_the_pair_is_seen_across_different_submissions_and_spellings(self):
        rows = [submission(1, "alice"), submission(2, "bob"), submission(5, "ALICE"), full_review(6, "Alice", 2), full_review(7, "BOB", 5)]
        self.assertEqual(states(rows), {6: "counts", 7: "held"})

    def test_one_direction_and_a_chain_do_not_wait(self):
        self.assertEqual(states(self.PAIR[:3]), {3: "counts"})
        rows = [submission(1, "alice"), submission(2, "bob"), submission(3, "carol"), full_review(4, "alice", 2), full_review(5, "bob", 3), full_review(6, "carol", 1)]
        self.assertEqual(states(rows), {4: "counts", 5: "counts", 6: "counts"})  # a ring of three is not seen: a known limit

    def test_a_review_that_does_not_count_cannot_freeze_an_honest_one(self):
        for other in (full_review(4, "bob", 1, **{REPORT: "ok"}), labelled(full_review(4, "bob", 1), "review-disqualified"), labelled(full_review(4, "bob", 1), "review-in-progress")):
            self.assertEqual(states([*self.PAIR[:3], other])[3], "counts")

    def test_nobody_waits_on_a_guess_while_github_does_not_answer(self):
        """alice reviews a submission of bob's that may never have passed; bob reviews alice. One run with an outage, then one without."""
        rows = [self.PAIR[0], without_pass(self.PAIR[1], "precheck-failed"), *self.PAIR[2:4]]
        self.assertEqual(states(rows, passed={}), {3: "unread", 4: "unread"})
        self.assertEqual(report(rows, passed={}), {"tell": [], "hold": [], "decided": [], "unread": [3, 4]})
        self.assertEqual(states(rows, passed={1: [], 2: []}), {3: "missing", 4: "counts"})                 # it never passed: no pair
        self.assertEqual(states(rows, passed={1: [], 2: [PASS]}), {3: "counts", 4: "held"})                # it did: a pair
        # The same while it is not known whether alice reviewed a repository of her own.
        rows[1] = self.PAIR[1]
        self.assertEqual(states(rows, passed={1: []})[4], "unread")
        self.assertEqual(states(rows, passed={1: [], 2: [(PASS[0], "alice")]}), {3: "missing", 4: "counts"})
        # A reason that is certain holds all the same.
        self.assertEqual(states(rows, {"alice": OLD, "bob": OPENED}, {1: []})[4], "held")

    def test_the_maintainer_reads_every_reason(self):
        text = report(self.PAIR, {"alice": OLD, "bob": OPENED})["hold"][0]["text"]
        self.assertIn("yours is the later review. Your GitHub account was less than 14 days old when you opened the review. The check is routine", text)

    def test_a_new_account_in_a_pair_and_one_nobody_answered_about_still_make_the_pair(self):
        for accounts, first in (({"alice": OPENED, "bob": OLD}, "held"), ({"bob": OLD}, "unread"), ({"alice": OLD}, "counts")):
            self.assertEqual(states(self.PAIR, accounts), {3: first, 4: "held"})


class MaintainerTests(unittest.TestCase):
    """needs-maintainer-check waits, review-cleared lets count, review-disqualified beats everything."""
    YOUNG = {**ACCOUNTS, "alice": OPENED}
    ROWS = NewAccountTests.ROWS

    def after(self, rows, accounts):
        """What the workflow leaves behind: its labels put on and taken off as the report asks."""
        found, rows = report(rows, accounts), [dict(row) for row in rows]
        for row in rows:
            if row["number"] in {entry["number"] for entry in found["hold"]}:
                row["labels"] = row["labels"] + [{"name": "needs-maintainer-check"}]
            if row["number"] in found["decided"]:
                row["labels"] = [label for label in row["labels"] if label["name"] != "needs-maintainer-check"]
        return found, rows

    def test_the_workflow_asks_once_and_then_leaves_it_to_the_maintainer(self):
        first, rows = self.after(self.ROWS, self.YOUNG)
        self.assertEqual([row["number"] for row in first["hold"]], [5])
        for _ in range(3):
            again, rows = self.after(rows, self.YOUNG)
            self.assertEqual(again, {"tell": [], "hold": [], "decided": [], "unread": []})
            self.assertEqual(credit(rows, accounts=self.YOUNG)["eligible_submissions"], [3])

    def test_a_decision_holds_in_every_later_run(self):
        for label, places in (("review-cleared", [3, 4]), ("review-disqualified", [3])):
            with self.subTest(label=label):
                _, rows = self.after(self.ROWS, self.YOUNG)
                found, rows = self.after([*rows[:-1], labelled(rows[-1], label)], self.YOUNG)
                self.assertEqual((found["hold"], found["decided"]), ([], [5]))
                for _ in range(3):
                    found, rows = self.after(rows, self.YOUNG)
                    self.assertEqual((found["hold"], found["decided"]), ([], []))
                    self.assertEqual(credit(rows, accounts=self.YOUNG)["eligible_submissions"], places)

    def test_ruled_out_beats_cleared_in_any_order(self):
        for names in (("review-cleared", "review-disqualified"), ("review-disqualified", "review-cleared", "needs-maintainer-check")):
            rows = [*self.ROWS[:-1], labelled(self.ROWS[-1], *names)]
            self.assertEqual(states(rows), {5: "disqualified"})
            self.assertEqual(credit(rows)["reviews_given"], 0)
            self.assertIn("This review earns no credit. A maintainer has ruled it out.", told(rows)[5])

    def test_cleared_covers_the_waiting_and_nothing_else(self):
        rows = PairTests.PAIR
        self.assertEqual(states([*rows[:3], labelled(rows[3], "review-cleared"), *rows[4:]]), {3: "counts", 4: "counts"})
        for boxes in ({REPORT: "ok"}, {"Submission issue number": "3"}, {"Submission issue number": "99"}):
            self.assertEqual(states([*self.ROWS[:-1], labelled(full_review(5, "alice", 1, **boxes), "review-cleared")]), {5: "missing"})

    def test_a_maintainer_can_put_any_review_on_hold(self):
        rows = [*self.ROWS[:-1], labelled(self.ROWS[-1], "needs-maintainer-check")]
        self.assertEqual(states(rows), {5: "held"})
        self.assertEqual(report(rows), {"tell": [], "hold": [], "decided": [], "unread": []})
        self.assertEqual(states(self.ROWS), {5: "counts"})

    def test_a_waiting_review_neither_earns_nor_blocks_another_one(self):
        rows = [*self.ROWS[:-1], labelled(self.ROWS[-1], "needs-maintainer-check"), full_review(6, "alice", 2)]
        self.assertEqual(credit(rows)["eligible_submissions"], [3, 4])

    def test_every_label_in_use_stands_in_the_setup_page(self):
        text = (ROOT / "SETUP.md").read_text(encoding="utf-8")
        used = {reciprocity.PASSED, reciprocity.HOLD, reciprocity.CLEARED, reciprocity.DISQUALIFIED}
        for name in ("credit.yml", "precheck.yml"):
            used |= set(re.findall(r"""['"]((?:precheck|credit|needs|review)-[a-z-]+)['"]""", (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")))
        used -= {"crossreview-credit"}
        self.assertGreater(len(used), 8)
        for name in used:
            self.assertIn(name, text.split("Create these labels")[1].split("\n")[0])
        details = (ROOT / "DETAILS.md").read_text(encoding="utf-8")
        for name in (reciprocity.HOLD, reciprocity.CLEARED, reciprocity.DISQUALIFIED):
            self.assertIn(f"`{name}`", details)
        self.assertIn(f"less than {reciprocity.MIN_ACCOUNT_AGE.days} days old", details)
        for label, (least, _) in reciprocity.SHORTEST.items():
            self.assertIn(f"at least {least}", details)


class LookUpTests(unittest.TestCase):
    """What the program asks GitHub, with answers made up here."""
    def look_up(self, rows, answers):
        asked = []

        def answer(request, timeout):
            path = request.full_url.removeprefix("https://api.github.com/")
            asked.append(path)
            result = answers.get(path, []) if "/comments?" in path else answers[path]  # no comments, unless the test says so
            if isinstance(result, list) and result and isinstance(result[0], Exception):
                result = result.pop(0) if len(result) > 1 else result[0]
            if isinstance(result, Exception):
                raise result
            return io.BytesIO(json.dumps(result).encode())

        with patch.object(reciprocity.urllib.request, "urlopen", side_effect=answer), patch.object(reciprocity.time, "sleep"), redirect_stderr(io.StringIO()) as said:
            known = reciprocity.look_up(rows, "owner/project", "fixture")
        return known, asked, said.getvalue()

    PATH = "repos/owner/project/issues/{}/comments?per_page=100&page=1"

    @staticmethod
    def refusal(code):
        return urllib.error.HTTPError("https://api.github.com/", code, "fixture", {}, io.BytesIO())

    def test_each_account_is_asked_for_once(self):
        rows = [submission(1, "bob"), submission(2, "carol"), full_review(5, "Alice", 1), full_review(6, "alice", 2), full_review(7, "dave", 1)]
        known, asked, _ = self.look_up(rows, {"users/alice": {"created_at": OLD}, "users/dave": {"created_at": OPENED}})
        self.assertEqual(known, ({"alice": OLD, "dave": OPENED}, {1: [], 2: []}))
        self.assertEqual(asked, ["users/alice", "users/dave", self.PATH.format(1), self.PATH.format(2)])          # what is needed first

    def test_nobody_is_asked_for_without_need(self):
        review = full_review(5, "alice", 1)
        for item in (labelled(review, "review-disqualified"), labelled(review, "review-in-progress"), full_review(5, "alice", 1, **{REPORT: "ok"}), full_review(5, "bob", 1)):
            self.assertEqual(self.look_up([submission(1, "bob"), item], {})[:2], (({}, {}), []))
        for item in (labelled(review, "review-cleared"), labelled(review, "needs-maintainer-check")):                # the account does not matter any more
            self.assertEqual(self.look_up([submission(1, "bob"), item], {})[:2], (({}, {1: []}), [self.PATH.format(1)]))

    def test_an_earlier_pass_is_read_from_the_comments_of_the_bot(self):
        rows, path = [without_pass(submission(1, "bob"), "precheck-failed"), full_review(5, "alice", 1)], "repos/owner/project/issues/1/comments?per_page=100&page="
        passed, failed = pass_report("Bob"), pass_report("bob", result="fail")
        failed["body"] += "\n\n**Pre-check: pass**"
        nowhere = {**passed, "body": "**Pre-check: pass**\n\nChecked commit: `" + "a" * 40 + "`."}                     # as it was written at first
        inside = {**passed, "body": "**Pre-check: pass**\n\n- `Checked: https://github.com/carol/x, default branch`\n" + passed["body"].split("Notes:\n")[1]}
        forged = [{**passed, "user": {"login": name, "type": kind}} for name, kind in (("bob", "User"), ("github-actions", "User"), ("github-actions[bot]", "User"), ("other[bot]", "Bot"))]
        twice = {**passed, "body": "**Pre-check: pass**\n\nChecked: https://github.com/carol/x, default branch\n" + passed["body"].split("Notes:\n")[1]}      # the last line is the workflow's own
        for comments, known in (([failed, passed], [PASS]), ([inside], [PASS]), ([twice], [PASS]), ([failed, nowhere, *forged, {"user": None, "body": None}], []), ([], [])):
            accounts = {"alice": OLD} if known else {}
            self.assertEqual(self.look_up(rows, {path + "1": comments, "users/alice": {"created_at": OLD}})[0], (accounts, {1: known}))
        many = {path + str(page): forged[:1] * 100 for page in range(1, 11)}
        self.assertEqual(self.look_up(rows, {**many, path + "3": [passed], "users/alice": {"created_at": OLD}})[0][1], {1: [PASS]})
        found, asked, _ = self.look_up(rows, {**many, "users/alice": {"created_at": OLD}})
        self.assertEqual((found[1], len(asked)), ({1: [("2026-11-30T12:00:00Z", reciprocity.MORE)]}, 11))

    def test_an_account_that_is_gone_waits_for_a_maintainer(self):
        rows = [submission(1, "bob"), full_review(5, "alice", 1)]
        known = self.look_up(rows, {"users/alice": self.refusal(404)})[0]
        self.assertEqual((known, states(rows, *known)), (({"alice": None}, {1: []}), {5: "held"}))

    def test_a_refusal_ends_the_asking_and_gives_no_credit(self):
        rows = [submission(1, "bob"), full_review(5, "alice", 1), full_review(6, "dave", 1)]
        for code in (403, 429):
            known, asked, said = self.look_up(rows, {"users/alice": self.refusal(code)})
            self.assertEqual((known, asked, states(rows, *known)), (({}, {}), ["users/alice"], {5: "unread", 6: "unread"}))
            self.assertIn("GitHub did not answer", said)

    def test_a_short_failure_is_tried_again_three_times_at_most(self):
        rows, good = [submission(1, "bob"), full_review(5, "alice", 1)], {"created_at": OLD}
        known, asked, _ = self.look_up(rows, {"users/alice": self.refusal(502)})
        self.assertEqual((known, len(asked)), (({}, {}), 3))
        calls = iter((OSError("fixture"), TimeoutError("fixture"), io.BytesIO(json.dumps(good).encode())))
        with patch.object(reciprocity.urllib.request, "urlopen", side_effect=lambda *a, **k: self.raised(next(calls))), patch.object(reciprocity.time, "sleep") as slept:
            self.assertEqual(reciprocity.read_json("https://api.github.com/users/alice", "fixture"), good)
        self.assertEqual(slept.call_count, 2)

    @staticmethod
    def raised(value):
        if isinstance(value, Exception):
            raise value
        return value


class CommandTests(unittest.TestCase):
    def run_command(self, *arguments, made):
        rows = [submission(1, "bob"), submission(2, "carol"), submission(3, "alice"), submission(4, "alice"), full_review(5, "alice", 1)]
        with patch.object(reciprocity, "fetch_issues", return_value=rows), patch.object(reciprocity, "read_json", side_effect=lambda url, token: {"created_at": made} if "/users/" in url else []) as asked, \
                patch.dict(reciprocity.os.environ, {"GITHUB_REPOSITORY": "owner/project", "GITHUB_TOKEN": "fixture"}), patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(reciprocity.main(["reciprocity.py", *arguments]), 0)
        self.assertEqual(asked.call_count, 2)
        return json.loads(out.getvalue())

    def test_both_ways_to_call_it_hold_a_new_account_back(self):
        for made, places, waiting in ((OPENED, [3], [5]), (OLD, [3, 4], [])):
            with self.subTest(made=made), tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / "reviews.json"
                self.assertEqual(self.run_command("--ledger", str(target), made=made)["alice"]["eligible_submissions"], places)
                found = json.loads(target.read_text(encoding="utf-8"))
                self.assertEqual(([row["number"] for row in found["hold"]], found["unread"], found["tell"]), (waiting, [], []))
                self.assertEqual(self.run_command("Alice", made=made)["eligible_submissions"], places)


class LiveTests(unittest.TestCase):
    """The ten issues of 1 January 2027: the new rules change nothing for them."""
    def setUp(self):
        live = json.loads((ROOT / "tests/live_issues.json").read_text(encoding="utf-8"))
        self.accounts, self.rows = live["accounts"], live["issues"]
        for row in self.rows:
            if "repository" in row:
                row.update(repository(row, row["repository"]))
            if "letters" in row:
                boxes = {label: "x" * count for label, count in row["letters"].items()}
                row["body"] = full_review(0, "", row["submission"], **{"Supporting report type": row["report_type"]}, **boxes)["body"]

    def test_all_eight_submissions_stay_cleared_and_the_review_counts(self):
        state = reciprocity.ledger(self.rows, "NMAIResearch/crossreview", self.accounts)
        self.assertEqual(state, {"nmairesearch": {"submissions": 8, "reviews_given": 0, "free": 1, "ok": True, "eligible_submissions": [1, 4, 5, 6, 7, 8, 9, 10]}})
        self.assertEqual(states(self.rows, self.accounts), {3: "counts"})

    def test_nobody_is_told_labelled_or_left_open(self):
        self.assertEqual(report(self.rows, self.accounts), {"tell": [], "hold": [], "decided": [], "unread": []})

    def test_the_reviewer_can_use_the_credit(self):
        own = {**submission(11, "reader"), "state": "open"}, {**submission(12, "reader"), "state": "open"}, {**submission(13, "reader"), "state": "open"}
        self.assertEqual(reciprocity.ledger([*self.rows, *own], None, self.accounts)["reader"]["eligible_submissions"], [11, 12])

    def test_a_review_in_return_waits_and_the_first_one_keeps_its_credit(self):
        rows = [*self.rows, {**submission(11, "reader"), "state": "open"}, full_review(12, "NMAIResearch", 11)]
        self.assertEqual(states(rows, {**self.accounts, "nmairesearch": OLD}), {3: "counts", 12: "held"})


if __name__ == "__main__":
    unittest.main()
