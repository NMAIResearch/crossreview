# Repository setup

Purpose: document the GitHub settings required by the review exchange.

Repository: NMAIResearch/crossreview. Enable public Issues, Actions and Pages. Serve Pages from main /docs.

Create these labels before opening the forms: submission, review, review-in-progress, precheck-pending, precheck-passed, precheck-failed, credit-cleared, credit-pending, needs-review-credit, needs-maintainer-check, review-cleared, review-disqualified.

The workflows use the repository-scoped GITHUB_TOKEN with contents:read and issues:write. Submitted repository code is never executed. Keep checkout credentials unpersisted and the LFS-smudge and hooks protections in the clone step. The actions are pinned to full commits; for an update, take the commit of the new version tag from GitHub and change all places at once.

After an operational outage, rerun the review-credit workflow manually. Do the same if a run of it fails because GitHub did not answer about a reviewer's account or an earlier pre-check: until then the review earns no credit or is judged by its labels alone, and nobody is labelled for it. A run by hand also tells every reviewer whose review does not count; other runs leave out those whose review has comments already, until its next edit. Edit or reopen a submission to rerun its pre-check. Close an abandoned submission: an open one that has passed its pre-check counts as work waiting for a review. Reopening it can make later submissions by others wait again, and so can deleting a submission or a review, or giving an older issue the submission label. Test the actual hosted forms, labels and queue after deployment; local fixture checks do not establish live GitHub integration.

## Reviews that wait for a maintainer

The credit workflow puts needs-maintainer-check on a review and writes one comment when the reviewer's account was less than 14 days old or has no start date, when the submission has 1,000 comments or more and its pre-checks cannot all be read, or when two people have reviewed each other's work and this is the later review ([the rule](DETAILS.md#supporting-reports-and-review-credit)). The review earns nothing until a maintainer decides:

1. Read the review.
2. Add review-cleared if it should count, or review-disqualified if it should not. The workflow runs by itself and takes needs-maintainer-check off.

- Removing needs-maintainer-check is not a decision: while its reason stands, the label and the comment come back.
- If the earlier review of two people is ruled out or deleted, the later one still waits for your decision.
- You can put needs-maintainer-check on any review yourself. It then waits for your decision as well.
- A decision covers that one review. A new review by the same account is judged afresh.
- To change a decision, change the label. If a review has both, review-disqualified wins.
- review-cleared stays in force when the reviewer edits the review, even if it then names another submission. The form, the submission and its repository are still checked each time. The age of the account and the pair are not.
- Only people with at least triage access to the repository can set labels.
