#!/usr/bin/env python3
"""Review-credit rule: the first submission is free; each later one needs one review given,
unless there is nothing by another author left to review.

Library use: credit_status(own, others, reviews) and parse_repo_url(issue_body).

Command use, inside a GitHub Action:
  reciprocity.py AUTHOR
  reciprocity.py --ledger [UNCOUNTED_FILE]
Reads GITHUB_REPOSITORY and GITHUB_TOKEN from the environment, counts the author's
issues labelled "submission" and "review", and prints JSON with the decision. With
--ledger it prints the decision for every author and, if a file is named, writes the
open reviews that earn no credit there, each with what is missing.
"""

import json
import os
import re
import sys
import urllib.parse
import urllib.request

FREE_SUBMISSIONS = 1
REPORT_TYPES = frozenset({"Human report", "Agent report"})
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


def review_target(item, submissions, repo=None):
    """Return (submission number, None) for a review that counts, else (None, what is missing)."""
    body = item.get("body")
    number = submission_number(issue_field(body, "Submission issue number"), repo)
    if number is None:
        return None, 'The box "Submission issue number" needs the number of one submission, for example 12, or a link to it.'
    if number not in submissions:
        return None, f"There is no submission with the number {number}."
    if submissions[number].get("user", {}).get("login", "").lower() == item.get("user", {}).get("login", "").lower():
        return None, "It is about your own submission. Only a review of someone else's work counts."
    for label in ("First pass, before reading the author's explanation", "What you did not check"):
        if not issue_field(body, label):
            return None, f'The box "{label}" is empty.'
    if issue_field(body, "Supporting report type") not in REPORT_TYPES:
        return None, 'The box "Supporting report type" needs Human report or Agent report.'
    if not issue_field(body, "Supporting report"):
        return None, 'The box "Supporting report" is empty.'
    return number, None


def submissions_of(issues):
    return {item["number"]: item for item in issues
            if "pull_request" not in item and "submission" in labels_of(item)}


def reviews_of(issues):
    """Yield posted reviews by people; notices, pull requests and bots are left out."""
    for item in issues:
        if "pull_request" in item or "review" not in labels_of(item) or "review-in-progress" in labels_of(item):
            continue
        user = item.get("user", {})
        if user.get("type") != "Bot" and LOGIN_RE.fullmatch(user.get("login", "")):
            yield item


def uncounted(issues, repo=None):
    """List open reviews that earn no credit because something is missing, with the reason."""
    submissions = submissions_of(issues)
    result = []
    for item in reviews_of(issues):
        reason = review_target(item, submissions, repo)[1]
        if reason and item.get("state") == "open":
            result.append({"number": item["number"], "reason": reason, "comments": item.get("comments", 0)})
    return result


def ledger(issues, repo=None):
    """Count distinct, linked reviews of other authors; content quality remains manual.

    The issues are read as they stand now. A closed submission by another author is no work to review; an open
    one is, whether or not the board shows it.
    """
    submissions = submissions_of(issues)
    authored, reviewed = {}, {}
    for item in submissions.values():
        author = item.get("user", {}).get("login", "").lower()
        authored.setdefault(author, []).append(item["number"])
    for item in reviews_of(issues):
        target = review_target(item, submissions, repo)[0]
        if target:
            first = reviewed.setdefault(item["user"]["login"].lower(), {})
            first[target] = min(item["number"], first.get(target, item["number"]))
    result = {}
    for author, numbers in authored.items():
        others = [number for number, item in submissions.items()
                  if number not in numbers and item.get("state") != "closed"]
        result[author] = credit_status(numbers, others, reviewed.get(author, {}))
    return result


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
    if len(argv) in {2, 3} and argv[1] == "--ledger":
        repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
        if not repo or not token:
            print("GITHUB_REPOSITORY and GITHUB_TOKEN are required", file=sys.stderr)
            return 2
        issues = fetch_issues(repo, token)
        if len(argv) == 3:
            with open(argv[2], "w", encoding="utf-8") as handle:
                json.dump(uncounted(issues, repo), handle)
        print(json.dumps(ledger(issues, repo)))
        return 0
    if len(argv) != 2 or not LOGIN_RE.match(argv[1]):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        print("GITHUB_REPOSITORY and GITHUB_TOKEN are required", file=sys.stderr)
        return 2
    author = argv[1]
    status = ledger(fetch_issues(repo, token), repo).get(author.lower(), credit_status([], [], {}))
    print(json.dumps(status))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
