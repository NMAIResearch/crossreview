"""Verify review-credit identities and complete issue-list retrieval."""
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import reciprocity


def submission(number, author):
    return {"number": number, "user": {"login": author}, "labels": [{"name": "submission"}, {"name": "precheck-passed"}]}


def ledger(rows, repo=None):
    """The ledger for reviewers whose accounts are old enough; tests/test_gaming.py has the others."""
    return reciprocity.ledger(rows, repo, {reciprocity.login_of(row): "2020-01-01T00:00:00Z" for row in rows})


def review(number, author, target, report_type="Human report"):
    return {"number": number, "user": {"login": author, "type": "User"}, "labels": [{"name": "review"}], "created_at": "2026-12-01T12:00:00Z",
            "body": f"### Submission issue number\n\n{target}\n\n### First pass, before reading the author's explanation\n\nA recorded finding.\n\n### What you did not check\n\nRuntime behaviour.\n\n### Supporting report type\n\n{report_type}\n\n### Supporting report\n\nA recorded account."}


def full_review(number, author, target, **boxes):
    """A review as GitHub writes it: every box of the form, in order, empty ones marked."""
    values = {"Submission issue number": target, "First pass, before reading the author's explanation": "Supported, README.md line 4.",
              "What you did not check": "Runtime behaviour.", "Supporting report type": "Human report",
              "Supporting report": "A recorded account.", **boxes}
    item = review(number, author, target)
    item["state"] = "open"
    item["body"] = "\n\n".join(f"### {label}\n\n{values.get(label, '_No response_')}" for label in reciprocity.REVIEW_FORM)
    return item


FIRST = "First pass, before reading the author's explanation"


class FormTests(unittest.TestCase):
    def test_known_headings_match_the_issue_forms(self):
        folder = Path(__file__).resolve().parents[1] / ".github/ISSUE_TEMPLATE"
        for name, known in (("submit-work.yml", reciprocity.SUBMISSION_FORM), ("post-review.yml", reciprocity.REVIEW_FORM)):
            with self.subTest(form=name):
                labels = re.findall(r"^      label: (.+)$", (folder / name).read_text(encoding="utf-8"), re.M)
                self.assertEqual(tuple(labels), known)

    def test_headings_inside_a_box_do_not_empty_it(self):
        for label in (FIRST, "What you did not check", "Supporting report"):
            for text in ("### Claim 1\n\nSupported, README.md line 4.", "Text.\n\n### Claim 2\n\nNot supported.",
                         "### Blocking problems\n\nNone found.", "### Tools used\n\nNone."):
                with self.subTest(label=label, text=text):
                    if text.startswith(("### Blocking", "### Tools")):  # the form's own next heading would end the box
                        text = "A summary of the claims.\n\n" + text
                    rows = [submission(1, "maker"), submission(3, "reader"), submission(4, "reader"),
                            full_review(5, "reader", 1, **{label: text})]
                    self.assertEqual(ledger(rows)["reader"]["eligible_submissions"], [3, 4])
                    self.assertEqual(reciprocity.report(rows)["tell"], [])

    def test_a_link_to_a_submission_here_is_a_number(self):
        for text in ("12", "#12", "https://github.com/owner/project/issues/12", "github.com/Owner/Project/issues/12#issue-5"):
            with self.subTest(text=text):
                self.assertEqual(reciprocity.submission_number(text, "owner/project"), 12)
        for text in ("0", "12 and 13", "12/13", "https://github.com/other/project/issues/12", "1https://github.com/owner/project/issues/2",
                     "https://github.com/owner/project/pull/12", "https://github.com/owner/project/issues/", ""):
            with self.subTest(text=text):
                self.assertIsNone(reciprocity.submission_number(text, "owner/project"))
        rows = [submission(1, "maker"), full_review(5, "reader", "https://github.com/owner/project/issues/1"), submission(6, "reader")]
        self.assertEqual(ledger(rows, "owner/project")["reader"]["reviews_given"], 1)
        self.assertEqual(ledger(rows, "other/project")["reader"]["reviews_given"], 0)

    def test_a_review_that_does_not_count_says_why(self):
        for boxes, words in (({"Submission issue number": "the first one"}, "for example 12, or a link to it"),
                             ({"Submission issue number": "99"}, "number 99"),
                             ({"Submission issue number": "6"}, "your own submission"),
                             ({FIRST: "_No response_"}, FIRST),
                             ({"What you did not check": ""}, "What you did not check"),
                             ({"Supporting report type": "_No response_"}, "Supporting report type"),
                             ({"Supporting report": " "}, '"Supporting report" is empty')):
            with self.subTest(boxes=boxes):
                rows = [submission(1, "maker"), submission(6, "reader"), full_review(5, "reader", 1, **boxes)]
                told = reciprocity.report(rows)["tell"]
                self.assertEqual([row["number"] for row in told], [5])
                self.assertIn(words, told[0]["text"])
                self.assertRegex(told[0]["text"], r"^This review does not earn credit yet\. .+\. Edit this review to put it right\. The check then runs again\.$")
                self.assertEqual(ledger(rows)["reader"]["reviews_given"], 0)

    def test_the_shared_cases_count_as_the_board_shows_them(self):
        shared = json.loads((Path(__file__).parent / "review_cases.json").read_text(encoding="utf-8"))
        for case in shared["cases"]:
            with self.subTest(case=case["name"]):
                rows = [submission(1, "maker"), submission(6, "reader"),
                        full_review(5, "reader", "1", **{**shared["boxes"], **case["change"]})]
                self.assertEqual(ledger(rows)["reader"]["reviews_given"], int(case["counts"]))

    def test_the_list_says_how_many_comments_a_review_already_has(self):
        fresh, told = full_review(5, "reader", "x"), full_review(6, "reader", "x")
        fresh["comments"], told["comments"] = 0, 3
        self.assertEqual([(row["number"], row["comments"]) for row in reciprocity.report([submission(1, "maker"), fresh, told])["tell"]],
                         [(5, 0), (6, 3)])

    def test_nobody_is_told_about_closed_reviews_notices_or_bots(self):
        rows = [submission(1, "maker")]
        for change in ("closed", "notice", "bot", "pull"):
            item = full_review(5, "reader", "x")
            if change == "closed": item["state"] = "closed"
            if change == "notice": item["labels"].append({"name": "review-in-progress"})
            if change == "bot": item["user"]["type"] = "Bot"
            if change == "pull": item["pull_request"] = {}
            with self.subTest(change=change):
                self.assertEqual(reciprocity.report(rows + [item])["tell"], [])

    def test_the_command_writes_both_files(self):
        rows = [submission(1, "maker"), full_review(5, "reader", "x")]
        with tempfile.TemporaryDirectory() as folder, patch.object(reciprocity, "fetch_issues", return_value=rows), \
                patch.dict(reciprocity.os.environ, {"GITHUB_REPOSITORY": "owner/project", "GITHUB_TOKEN": "fixture"}), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            target = Path(folder) / "reviews.json"
            self.assertEqual(reciprocity.main(["reciprocity.py", "--ledger", str(target)]), 0)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["tell"][0]["number"], 5)
            self.assertEqual(json.loads(out.getvalue())["maker"]["eligible_submissions"], [1])


class LedgerTests(unittest.TestCase):
    def test_final_report_preserves_markdown_headings(self):
        for report in ("### What I checked\n\nI read the README.",
                       "I read the README.\n\n### Evidence\n\nREADME.md, introduction."):
            with self.subTest(report=report):
                item = review(2, "reader", 1)
                item["body"] = item["body"].split("### Supporting report\n", 1)[0] + "### Supporting report\n\n" + report
                self.assertEqual(reciprocity.issue_field(item["body"], "Supporting report"), report)
                self.assertEqual(ledger([submission(1, "maker"), submission(3, "reader"), item])["reader"]["reviews_given"], 1)

    def test_final_report_still_rejects_empty_and_no_response(self):
        for report in ("", " \n ", "_No response_"):
            with self.subTest(report=report):
                item = review(2, "reader", 1)
                item["body"] = item["body"].split("### Supporting report\n", 1)[0] + "### Supporting report\n\n" + report
                self.assertEqual(reciprocity.issue_field(item["body"], "Supporting report"), "")
                self.assertEqual(ledger([submission(1, "maker"), submission(3, "reader"), item])["reader"]["reviews_given"], 0)

    def test_one_report_of_either_type_is_sufficient(self):
        for report_type in ("Human report", "Agent report"):
            with self.subTest(report_type=report_type):
                rows = [submission(1, "alice"), submission(2, "alice"), submission(3, "bob"),
                        review(4, "alice", 3, report_type)]
                state = ledger(rows)["alice"]
                self.assertEqual(state["reviews_given"], 1)
                self.assertEqual(state["eligible_submissions"], [1, 2])

    def test_missing_unknown_or_empty_report_does_not_earn_credit(self):
        for variation in ("missing_type", "unknown_type", "missing_report", "empty_report"):
            with self.subTest(variation=variation):
                item = review(4, "alice", 3)
                if variation == "missing_type":
                    item["body"] = item["body"].replace("Human report", "_No response_")
                if variation == "unknown_type":
                    item["body"] = item["body"].replace("Human report", "Other report")
                if variation == "missing_report":
                    item["body"] = item["body"].split("### Supporting report\n")[0]
                if variation == "empty_report":
                    item["body"] = item["body"].replace("A recorded account.", "_No response_")
                state = ledger([submission(1, "alice"), submission(2, "alice"),
                                            submission(3, "bob"), item])["alice"]
                self.assertEqual(state["reviews_given"], 0)

    def test_both_report_types_for_one_submission_still_earn_one_credit(self):
        rows = [submission(1, "alice"), submission(2, "alice"), submission(3, "bob"),
                review(4, "alice", 3, "Human report"), review(5, "alice", 3, "Agent report")]
        state = ledger(rows)["alice"]
        self.assertEqual(state["reviews_given"], 1)

    def test_first_submission_stays_free_when_later_submissions_owe_reviews(self):
        rows = [submission(4, "alice"), submission(2, "alice"), submission(3, "alice"), submission(1, "bob")]
        state = ledger(rows)["alice"]
        self.assertFalse(state["ok"])
        self.assertEqual(state["eligible_submissions"], [2])

    def test_review_unlocks_only_the_next_submission(self):
        rows = [submission(1, "bob"), submission(2, "carol"), submission(3, "alice"), submission(4, "alice"), submission(5, "alice"), review(6, "alice", 1)]
        self.assertEqual(ledger(rows)["alice"]["eligible_submissions"], [3, 4])

    def test_an_author_alone_needs_no_reviews_and_keeps_every_place(self):
        alone = [submission(number, "alice") for number in (1, 2, 3)]
        self.assertEqual(ledger(alone)["alice"]["eligible_submissions"], [1, 2, 3])
        others = alone + [submission(4, "bob"), submission(5, "carol"), submission(6, "alice")]
        state = ledger(others)["alice"]
        self.assertEqual((state["ok"], state["eligible_submissions"]), (False, [1, 2, 3]))
        # The places given while alone are not owed afterwards: one review clears the next submission.
        self.assertEqual(ledger(others + [review(7, "alice", 4)])["alice"]["eligible_submissions"], [1, 2, 3, 6])

    def test_a_review_that_leaves_nothing_to_review_clears_all_that_wait(self):
        rows = [submission(1, "bob"), submission(2, "alice"), submission(3, "alice"), submission(4, "alice")]
        self.assertEqual(ledger(rows)["alice"]["eligible_submissions"], [2])
        rows += [review(5, "alice", 1), submission(6, "alice"), submission(7, "carol"), submission(8, "alice")]
        self.assertEqual(ledger(rows)["alice"]["eligible_submissions"], [2, 3, 4, 6])

    def test_a_review_given_is_used_once(self):
        rows = [submission(1, "alice"), submission(2, "bob"), review(3, "alice", 2), submission(4, "alice"),
                submission(5, "carol"), submission(6, "alice")]
        self.assertEqual(ledger(rows)["alice"]["eligible_submissions"], [1, 4])

    def test_an_issue_that_is_both_submission_and_review_is_two_events(self):
        both = {**review(3, "alice", 1), "labels": [{"name": "review"}, {"name": "submission"}]}
        rows = [submission(1, "bob"), submission(2, "carol"), both, submission(4, "alice")]
        state = ledger(rows)["alice"]
        self.assertEqual((state["reviews_given"], state["eligible_submissions"]), (1, [3, 4]))
        self.assertEqual(ledger([rows[0], rows[2], rows[3]])["alice"]["eligible_submissions"], [3, 4])

    def test_a_review_counts_from_its_number_and_never_before_its_target(self):
        rows = [submission(1, "bob"), submission(2, "alice"), submission(4, "alice"), submission(5, "carol"), submission(6, "alice")]
        # Opened as number 3 and finished by an edit after number 6: it still counts from 3.
        self.assertEqual(ledger(rows + [review(3, "alice", 1)])["alice"]["eligible_submissions"], [2, 4])
        # Number 2 was edited to point at number 5. It is no credit before 5, so number 3 does not use it up.
        early = [submission(1, "alice"), review(2, "alice", 5), submission(3, "alice"), submission(4, "bob"),
                 submission(5, "carol"), submission(6, "alice")]
        self.assertEqual(ledger(early)["alice"]["eligible_submissions"], [1, 3, 6])

    def test_what_can_make_a_submission_wait_again(self):
        """The credit follows the issues as they stand. These are the changes the README names."""
        def places(rows): return ledger(rows)["alice"]["eligible_submissions"]
        reviewed = [submission(1, "bob"), submission(2, "carol"), submission(3, "alice"), submission(4, "alice"), review(5, "alice", 1)]
        self.assertEqual(places(reviewed), [3, 4])
        self.assertEqual(places(reviewed[:-1]), [3])                                     # the review is deleted
        self.assertEqual(places(reviewed[1:]), [3])                                      # its target is deleted
        closed_on = lambda day: [{**reviewed[0], "state": "closed", "closed_at": f"2026-12-{day}T12:00:00Z"}] + reviewed[1:]
        self.assertEqual(places(closed_on("02")), [3, 4])                                # a target closed later still counts
        edited = {**reviewed[-1], "body": reviewed[-1]["body"].replace("Runtime behaviour.", "")}
        self.assertEqual(places(reviewed[:-1] + [edited]), [3])                          # an edit empties a box
        for labels in ([], [{"name": "review"}, {"name": "review-in-progress"}]):         # a label changes
            self.assertEqual(places(reviewed[:-1] + [{**reviewed[-1], "labels": labels}]), [3])
        closed = [{**submission(1, "bob"), "state": "closed"}, submission(2, "alice"), submission(3, "alice"), submission(4, "carol")]
        self.assertEqual(places(closed), [2, 3])
        self.assertEqual(places([submission(1, "bob")] + closed[1:]), [2])                # another author's is reopened

    def test_a_review_that_names_another_submission_later_can_cost_places(self):
        """One review counts before and after the edit; the order of the numbers makes the difference."""
        rows = [submission(1, "bob")] + [submission(number, "alice") for number in range(2, 7)] + [submission(8, "carol")]
        before, after = (ledger(rows + [review(7, "alice", target)])["alice"] for target in (1, 8))
        self.assertEqual((before["reviews_given"], before["eligible_submissions"]), (1, [2, 3, 4, 5, 6]))
        self.assertEqual((after["reviews_given"], after["eligible_submissions"]), (1, [2, 3]))

    def test_an_older_issue_that_becomes_a_submission_later_can_cost_places(self):
        def places(rows): return ledger(rows)["alice"]["eligible_submissions"]
        def plain(number, author): return {**submission(number, author), "labels": []}
        own = [submission(1, "bob"), plain(2, "alice"), submission(3, "alice")]
        self.assertEqual(places(own), [3])
        self.assertEqual(places([own[0], submission(2, "alice"), own[2]]), [2])           # the author's own older issue
        other = [plain(1, "bob"), submission(2, "alice"), submission(3, "alice")]
        self.assertEqual(places(other), [2, 3])
        self.assertEqual(places([submission(1, "bob")] + other[1:]), [2])                 # another author's older issue
        reviewed = [submission(1, "bob"), submission(2, "carol"), submission(3, "alice"), submission(4, "alice"), review(5, "alice", 1)]
        self.assertEqual(places(reviewed), [3, 4])
        self.assertEqual(places([plain(1, "bob")] + reviewed[1:]), [3])                   # the reviewed submission loses its label

    def test_a_closed_submission_does_not_wait_for_a_review(self):
        rows = [{**submission(1, "bob"), "state": "open"}, submission(2, "alice"), submission(3, "alice")]
        self.assertFalse(ledger(rows)["alice"]["ok"])
        rows[0]["state"] = "closed"
        self.assertTrue(ledger(rows)["alice"]["ok"])

    def test_distinct_other_author_review_clears_second_submission(self):
        rows = [submission(1, "bob"), submission(2, "carol"), submission(3, "alice"), submission(4, "alice"), review(5, "alice", 1)]
        self.assertTrue(ledger(rows)["alice"]["ok"])

    def test_self_missing_and_duplicate_reviews_do_not_inflate_credit(self):
        rows = [submission(1, "bob"), submission(2, "carol"), submission(3, "Alice"), submission(4, "alice"), submission(5, "alice"),
                review(6, "alice", 3), review(7, "alice", 999), review(8, "alice", 1), review(9, "ALICE", 1)]
        state = ledger(rows)["alice"]
        self.assertEqual(state["reviews_given"], 1)
        self.assertFalse(state["ok"])

    def test_in_progress_bot_pull_request_and_empty_review_do_not_count(self):
        for variation in ("progress", "bot", "pull", "empty"):
            with self.subTest(variation=variation):
                item = review(4, "alice", 3)
                if variation == "progress": item["labels"].append({"name": "review-in-progress"})
                if variation == "bot": item["user"]["type"] = "Bot"
                if variation == "pull": item["pull_request"] = {}
                if variation == "empty": item["body"] = "### Submission issue number\n\n3"
                state = ledger([submission(1, "alice"), submission(2, "alice"), submission(3, "bob"), item])["alice"]
                self.assertEqual(state["reviews_given"], 0)

    def test_deleting_or_breaking_review_revokes_available_credit(self):
        rows = [submission(1, "bob"), submission(2, "alice"), submission(3, "alice")]
        self.assertFalse(ledger(rows)["alice"]["ok"])
        self.assertTrue(ledger(rows + [review(4, "alice", 1)])["alice"]["ok"])

    def test_pagination_retrieves_all_pages(self):
        batches = [io.BytesIO(json.dumps([submission(i, "alice") for i in range(100)]).encode()), io.BytesIO(b"[]")]
        with patch.object(reciprocity.urllib.request, "urlopen", side_effect=batches) as fetch:
            self.assertEqual(len(reciprocity.fetch_issues("owner/project", "fixture")), 100)
            self.assertEqual(fetch.call_count, 2)

    def test_failed_fetch_does_not_return_partial_ledger(self):
        with patch.object(reciprocity.urllib.request, "urlopen", side_effect=OSError("fixture refusal")):
            with self.assertRaises(OSError): reciprocity.fetch_issues("owner/project", "fixture")

    def test_invalid_repository_never_contacts_network(self):
        with patch.object(reciprocity.urllib.request, "urlopen") as fetch:
            for repo in ("owner/..", "owner/project/extra", "https://example.com"):
                with self.assertRaises(ValueError): reciprocity.fetch_issues(repo, "fixture")
            fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
