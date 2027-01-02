#!/usr/bin/env python3
"""Review-credit rule: the first submission is free; each later one needs one review given,
unless there is nothing by another author left to review.

Library use: credit_status(own, others, reviews) and parse_repo_url(issue_body).

Command use, inside a GitHub Action:
  reciprocity.py AUTHOR
  reciprocity.py --ledger [REVIEWS_FILE]
Reads GITHUB_REPOSITORY and GITHUB_TOKEN from the environment, counts the author's
issues labelled "submission" and "review", and prints JSON with the decision. With
--ledger it prints the decision for every author and, if a file is named, writes there
which reviewers to tell what, which reviews wait for a maintainer, and which could not
be decided because GitHub did not answer.
"""

import functools
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

FREE_SUBMISSIONS = 1
REPORT_TYPES = frozenset({"Human report", "Agent report"})
# Letters and digits that a box of a review needs, with an example for the reviewer. docs/review-board.js has the same numbers.
SHORTEST = {"First pass, before reading the author's explanation": (14, 'a verdict and its place, such as "Claim 1: supported, README.md line 4"'),
            "What you did not check": (8, 'one thing you left out, such as "I did not run it"'),
            "Supporting report": (14, "a few lines of your own, or a link to your report")}
MIN_ACCOUNT_AGE = timedelta(days=14)
PASSED = "precheck-passed"
HOLD, CLEARED, DISQUALIFIED = "needs-maintainer-check", "review-cleared", "review-disqualified"
EDIT = " Edit this review to put it right. The check then runs again."
# The line that .github/workflows/precheck.yml writes under each report. MORE is no owner: it marks where the reading of comments ended.
CHECKED = re.compile(r"^Checked: https://github\.com/([A-Za-z0-9-]{1,39})/[A-Za-z0-9._-]{1,100}, default branch", re.MULTILINE)
COMMENT_PAGES, MORE = 10, ""
REPO_URL_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})(?:[/?#]\S*)?",
                         re.IGNORECASE | re.ASCII)
LOGIN_RE = re.compile(r"^[A-Za-z0-9-]{1,39}$")
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")
# The labels of each issue form, in form order; tests compare them with .github/ISSUE_TEMPLATE.
SUBMISSION_FORM = ("Project domain (optional)", "Repository URL", "What it claims to do",
                   "Preferred supporting report (optional)", "AI tools used",
                   "Problems you already know about", "Terms")
REVIEW_FORM = ("Submission issue number", "Your domain experience (optional)",
               "First pass, before reading the author's explanation", "Blocking problems", "Other problems",
               "After reading the author's explanation", "What you did not check", "Tools used",
               "Supporting report type", "Supporting report")


def credit_status(own, others, reviews):
    """Return an author's credit decision, worked out from issue numbers alone.

    own: the author's submissions. others: the submissions of other authors that count as work to review.
    reviews: for each submission the author has reviewed, the number of the first review that counts.
    Submissions and reviews are read in number order. The first submission is free. A later one uses up a
    review given, or needs none if at that point nothing by others is left to review. Otherwise it waits: the
    next review clears the oldest one that waits, and a review that leaves nothing to review clears them all.
    A review counts from its own number, and never before the submission it is about. An issue that is both a
    review and a submission is read as two events, the review first.
    """
    own = sorted(own)
    done = {target: max(number, target) for target, number in reviews.items()}
    cleared, waiting, unused = own[:FREE_SUBMISSIONS], [], 0
    for number, is_submission in sorted([(number, False) for number in done.values()]
                                        + [(number, True) for number in own[FREE_SUBMISSIONS:]]):
        if is_submission:
            waiting.append(number)
        else:
            unused += 1
        nothing_left = all(done.get(other, number + 1) <= number for other in others if other < number)
        while waiting and (unused or nothing_left):
            cleared.append(waiting.pop(0))
            unused = max(0, unused - 1)
    return {"submissions": len(own), "reviews_given": len(reviews), "free": FREE_SUBMISSIONS,
            "ok": not waiting, "eligible_submissions": sorted(cleared)}


def parse_repo_url(body):
    """Return https://github.com/OWNER/NAME from the form's Repository URL box, or None.

    Only that box is read. Page endings such as /tree/main are cut off. An address that
    cannot be read, or two different ones, give None: another repository is never guessed.
    """
    found = set()
    for word in issue_field(body, "Repository URL").split():
        if "github.com" not in word.lower():
            continue
        match = REPO_URL_RE.fullmatch(word.strip("<>"))
        name = match.group(2).removesuffix(".git") if match else ""
        if name in {"", ".", ".."}:
            return None
        found.add(f"https://github.com/{match.group(1)}/{name}")
    return found.pop() if len(found) == 1 else None


@functools.lru_cache(maxsize=None)
def repo_owner(body):
    """Return the owner in a submission's repository address, in small letters, or None."""
    address = parse_repo_url(body)
    return address and address.split("/")[3].lower()


@functools.lru_cache(maxsize=None)
def issue_field(body, label):
    """Read one issue-form field. Only the form's own headings, in form order, end a field.

    A heading that would jump over boxes still to come is text that somebody wrote in a box.
    """
    form = SUBMISSION_FORM if label in SUBMISSION_FORM else REVIEW_FORM
    rows = str(body or "").split("\n")
    headings = [row[4:].strip() if row.startswith("### ") else None for row in rows]
    last = {heading: index for index, heading in enumerate(headings)}
    position, lines = -1, []
    for index, (row, heading) in enumerate(zip(rows, headings)):
        if heading in form[position + 1:] and all(last.get(name, -1) < index for name in form[position + 1:form.index(heading)]):
            position = form.index(heading)
        elif position >= 0 and form[position] == label:
            lines.append(row)
    value = "\n".join(lines).strip()
    return "" if value == "_No response_" else value


def labels_of(issue):
    return {label if isinstance(label, str) else label.get("name")
            for label in issue.get("labels", [])}


def submission_number(value, repo=None):
    """Read 12, #12 or a link to issue 12 of this repository; anything else gives None."""
    patterns = [r"#?([1-9][0-9]{0,14})"]
    if repo:
        patterns.append(rf"(?a:(?:https?://)?(?:www\.)?github\.com/{re.escape(repo)}/issues/([1-9][0-9]{{0,14}}))(?:[/?#]\S*)?")
    for pattern in patterns:
        match = re.fullmatch(pattern, value, re.IGNORECASE)
        if match:
            return int(match.group(1))
    return None


def login_of(item):
    return ((item.get("user") or {}).get("login") or "").lower()


def review_target(item, submissions, repo=None):
    """Return (submission number, None) for a review in order, else (None, what is missing and what helps)."""
    body = item.get("body")
    number = submission_number(issue_field(body, "Submission issue number"), repo)
    if number is None:
        return None, 'The box "Submission issue number" needs the number of one submission, for example 12, or a link to it.' + EDIT
    if number not in submissions:
        return None, f"There is no submission with the number {number}." + EDIT
    submission = submissions[number]
    if login_of(submission) == login_of(item):
        return None, "It is about your own submission. Only a review of someone else's work counts." + EDIT
    for label, (shortest, example) in SHORTEST.items():
        text = visible(issue_field(body, label))
        if not text:
            return None, f'The box "{label}" is empty.' + EDIT
        if sum(map(str.isalnum, text)) < shortest:
            return None, f'The box "{label}" is too short. It needs at least {shortest} letters or digits: {example}.' + EDIT
    if issue_field(body, "Supporting report type") not in REPORT_TYPES:
        return None, 'The box "Supporting report type" needs Human report or Agent report.' + EDIT
    if submission.get("state") == "closed":
        opened, closed = moment(item.get("created_at")), moment(submission.get("closed_at"))
        if not opened or not closed or opened > closed:
            return None, f"Submission {number} was already closed when you opened this review. The review counts if the author opens that submission again."
    return number, None


def visible(text):
    """A box without its HTML comments, which GitHub does not show. One that is never closed hides the rest of the box."""
    return re.sub(r"<!--.*?(?:-->|\Z)", "", text, flags=re.DOTALL).strip()


def owners_reviewed(submission, passes, item):
    """Whose repository a review is about: every one that had passed the pre-check here when the review was opened.

    So no later change of the address turns a review of one's own repository into another, or an honest one into that.
    If none had passed yet, those that passed later and the present one stand for it.
    """
    passes = [(at, owner) for at, owner in passes if owner != MORE]
    before = {owner for at, owner in passes if not later(at, item)}
    return before or {owner for _, owner in passes} | {repo_owner(submission.get("body"))}


def later(at, item):
    """True if a time is known to lie after the opening of an issue."""
    at, opened = moment(at), moment(item.get("created_at"))
    return bool(at and opened and at > opened)


def moment(text):
    """Read a time as GitHub writes it, or None."""
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None


def submissions_of(issues):
    return {item["number"]: item for item in issues
            if "pull_request" not in item and "submission" in labels_of(item)}


def reviews_of(issues):
    """Yield posted reviews by people; notices, pull requests and bots are left out."""
    for item in issues:
        if "pull_request" in item or "review" not in labels_of(item) or "review-in-progress" in labels_of(item):
            continue
        user = item.get("user") or {}
        if user.get("type") != "Bot" and LOGIN_RE.fullmatch(user.get("login") or ""):
            yield item


def place(row):
    """Where a review stands in the order of reviews: by its number, but never before the submission it is about."""
    return max(row["item"]["number"], row["target"]), row["item"]["number"]


def judge(issues, repo=None, accounts=None, passed=None):
    """Decide about every posted review, as {number: {"state", "target", "text", "ask"}}.

    accounts: when each reviewer's account was made, by login in small letters; None where GitHub shows no time.
    passed: the passed pre-checks of a submission as (time, owner of the repository), by number. Without this argument only
    the labels and the present addresses are looked at.

    disqualified  A maintainer ruled it out. Nothing else is looked at.
    missing       Something the rule asks for is not there; the text says what.
    unread        GitHub has not answered yet what matters here. No credit, and nobody is told or labelled.
    held          It waits for a maintainer: the label is on it, the account was new, or the author had reviewed this
                  reviewer before. Of two people who review each other, only the later review waits.
    counts        It is in order, and nothing holds it or a maintainer cleared it.

    "ask" names what GitHub has to be asked for. A review that counts can have questions too: the answer may change it.
    """
    asking, accounts, passed = passed is not None, accounts or {}, passed or {}
    submissions, rows, certain, possible = submissions_of(issues), {}, {}, {}
    for item in reviews_of(issues):
        target, text = review_target(item, submissions, repo)
        row = rows[item["number"]] = {"item": item, "target": target, "text": text, "state": "missing" if text else "counts", "ask": set()}
        if DISQUALIFIED in labels_of(item):
            row.update(state="disqualified", text="A maintainer has ruled it out. If you think that is a mistake, say so in a comment here.")
        elif target:
            labelled, known, passes = PASSED in labels_of(submissions[target]), target in passed, passed.get(target) or []
            own = login_of(item) in owners_reviewed(submissions[target], passes, item)
            if not known and (asking or not labelled):
                row["ask"].add(("submission", target))
            if row["ask"] and (own or not labelled):
                row["state"] = "unread"
            elif own:
                present = repo_owner(submissions[target].get("body")) == login_of(item)
                row.update(state="missing", text=("You own the submitted repository." if present else "This submission named a repository of yours when you opened this review, or before.")
                           + " Only a review of someone else's repository counts." + EDIT)
            elif not labelled and not any(owner != MORE for _, owner in passes):
                # Once is enough: what an author changes later takes no credit away from the reviewer. MORE is no pass, it only says that one may be unread.
                if passes:
                    row.update(state="held", text=f"Submission {target} has too many comments to see whether it has passed the automatic pre-check.")
                else:
                    row.update(state="missing", text=f"Submission {target} has not passed the automatic pre-check. The review counts by itself once it has.")
            elif any(owner == MORE and not later(at, item) for at, owner in passes):
                row.update(state="held", text=f"Submission {target} has too many comments to see which repository was checked.")
        if row["state"] not in {"disqualified", "missing"}:
            pair, pairs = (login_of(item), login_of(submissions[target])), possible if row["ask"] else certain
            pairs[pair] = min(place(row), pairs.get(pair, place(row)))
    for row in rows.values():
        labels, login = labels_of(row["item"]), login_of(row["item"])
        if row["state"] not in {"counts", "held"}:
            continue
        if CLEARED in labels or HOLD in labels:
            row["state"] = "counts" if CLEARED in labels else "held"
            continue
        returned = login_of(submissions[row["target"]]), login
        opened, made, reasons = moment(row["item"].get("created_at")), moment(accounts.get(login)), [row["text"]] if row["text"] else []
        if certain.get(returned, place(row)) < place(row):
            reasons.append(f"You and the author of submission {row['target']} have reviewed each other's work, and yours is the later review.")
        if login not in accounts:
            row["ask"].add(("account", login))
        elif not opened or not made:
            reasons.append("GitHub shows no start date for your account.")
        elif opened - made < MIN_ACCOUNT_AGE:
            reasons.append(f"Your GitHub account was less than {MIN_ACCOUNT_AGE.days} days old when you opened the review.")
        if reasons:
            row.update(state="held", text=" ".join(reasons))
        elif login not in accounts or possible.get(returned, place(row)) < place(row):
            row["state"] = "unread"  # also if the author's earlier review may turn out to be none: nobody is labelled on a guess
    return rows


def report(issues, repo=None, accounts=None, passed=None):
    """Return what the workflow has to do about the reviews. A second run with nothing changed asks for nothing new.

    tell: open reviews that earn no credit, with the comment for each. hold: reviews to label for a maintainer, with
    the comment. decided: reviews whose label for a maintainer can go. unread: reviews GitHub did not answer about, so that
    they earn no credit, or count only as far as the labels show.
    """
    result = {"tell": [], "hold": [], "decided": [], "unread": []}
    for number, row in judge(issues, repo, accounts, passed).items():
        labels, item = labels_of(row["item"]), row["item"]
        if row["state"] == "missing" and item.get("state") == "open":
            result["tell"].append({"number": number, "text": "This review does not earn credit yet. " + row["text"], "comments": item.get("comments", 0)})
        if row["state"] == "disqualified" and item.get("state") == "open":
            result["tell"].append({"number": number, "text": "This review earns no credit. " + row["text"], "comments": item.get("comments", 0)})
        if row["state"] == "held" and HOLD not in labels:
            result["hold"].append({"number": number, "text": f"This review waits for a maintainer's check before it can earn credit. {row['text']} The check is routine, and there is nothing you need to do."})
        if HOLD in labels and labels & {CLEARED, DISQUALIFIED}:
            result["decided"].append(number)
        if row["state"] == "unread" or row["state"] == "counts" and row["ask"]:
            result["unread"].append(number)
    return result


def ledger(issues, repo=None, accounts=None, passed=None):
    """Count distinct, linked reviews of other authors; content quality remains manual.

    The issues are read as they stand now. Work to review is an open submission by another author that has passed the
    pre-check and never with a repository of the author's own, as far as known: only for such a one can a review earn credit.
    """
    submissions = submissions_of(issues)
    authored, reviewed = {}, {}
    for item in submissions.values():
        authored.setdefault(login_of(item), []).append(item["number"])
    for number, row in judge(issues, repo, accounts, passed).items():
        if row["state"] == "counts":
            first = reviewed.setdefault(login_of(row["item"]), {})
            first[row["target"]] = min(number, first.get(row["target"], number))
    work = {number: {repo_owner(item.get("body"))} | {owner for _, owner in (passed or {}).get(number) or [] if owner != MORE}
            for number, item in submissions.items() if item.get("state") != "closed" and PASSED in labels_of(item)}
    return {author: credit_status(numbers, [number for number, owners in work.items() if number not in numbers and author not in owners],
                                  reviewed.get(author, {}))
            for author, numbers in authored.items()}


def read_json(url, token):
    """Read one GitHub address, three times at most. None if there is nothing; a refusal is not asked again."""
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}"})
    for last in (False, False, True):
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            error.close()
            if error.code in {404, 410}:
                return None
            if last or error.code < 500:
                raise
        except (OSError, http.client.HTTPException):
            if last:
                raise
        time.sleep(2)


def passed_before(repo, number, token):
    """The passed pre-checks of a submission, as (time, owner of the repository in small letters), oldest first.

    They are read from the comments of GitHub's own bot; the author cannot change those. A report without the address that
    was checked says nothing here. If there are more comments than are read, the last entry is (time of the last one read, MORE).
    """
    passes = []
    for page in range(1, COMMENT_PAGES + 1):
        rows = read_json(f"https://api.github.com/repos/{repo}/issues/{number}/comments?per_page=100&page={page}", token) or []
        for row in rows:
            user, body = row.get("user") or {}, str(row.get("body"))
            owners = CHECKED.findall(body)
            if user.get("login") == "github-actions[bot]" and user.get("type") == "Bot" and body.startswith("**Pre-check: pass**") and owners:
                passes.append((row.get("created_at"), owners[-1].lower()))
        if len(rows) < 100:
            return passes
    return [*passes, (rows[-1].get("created_at"), MORE)]


def look_up(issues, repo, token):
    """Ask GitHub for what the issue list does not hold, once for each name, and return (accounts, passed).

    At the first failure the asking ends, so what a review cannot do without is asked for first. What is not known then
    earns no credit in this run.
    """
    accounts, passed = {}, {}
    try:
        for _ in range(2):  # a review may need an answer about its submission first, and then one about its account
            rows = judge(issues, repo, accounts, passed).values()
            needed = {ask for row in rows if row["state"] == "unread" for ask in row["ask"]}
            for kind, name in [*sorted(needed), *sorted({ask for row in rows for ask in row["ask"]} - needed)]:
                if kind == "account":
                    accounts[name] = (read_json(f"https://api.github.com/users/{name}", token) or {}).get("created_at")
                else:
                    passed[name] = passed_before(repo, name, token)
    except (OSError, ValueError, http.client.HTTPException) as error:
        print(f"GitHub did not answer: {type(error).__name__} {error}", file=sys.stderr)
    return accounts, passed


def fetch_issues(repo, token):
    """Read the complete issue inventory or fail without issuing a partial ledger."""
    if not REPOSITORY_RE.fullmatch(repo) or repo.split("/")[1] in {".", ".."}:
        raise ValueError("invalid GitHub repository")
    result = []
    for page in range(1, 101):
        url = f"https://api.github.com/repos/{repo}/issues?state=all&per_page=100&page={page}"
        request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                       "Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(request, timeout=30) as response:
            items = json.load(response)
        if not isinstance(items, list):
            raise ValueError("unexpected GitHub issue response")
        result.extend(items)
        if len(items) < 100:
            return result
    raise ValueError("issue inventory exceeded the complete-read limit")


def count_issues(repo, token, author, label):
    query = f"repo:{repo} is:issue author:{author} label:{label}"
    url = "https://api.github.com/search/issues?" + urllib.parse.urlencode({"q": query, "per_page": 1})
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return int(json.load(response)["total_count"])


def main(argv):
    whole = len(argv) in {2, 3} and argv[1] == "--ledger"
    if not whole and (len(argv) != 2 or not LOGIN_RE.match(argv[1])):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        print("GITHUB_REPOSITORY and GITHUB_TOKEN are required", file=sys.stderr)
        return 2
    issues = fetch_issues(repo, token)
    known = look_up(issues, repo, token)
    result = ledger(issues, repo, *known)
    if len(argv) == 3:
        with open(argv[2], "w", encoding="utf-8") as handle:
            json.dump(report(issues, repo, *known), handle)
    print(json.dumps(result if whole else result.get(argv[1].lower(), credit_status([], [], {}))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
