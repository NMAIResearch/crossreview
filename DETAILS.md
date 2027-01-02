# crossreview: full reference

This page holds full participation rules, supporting report guidelines, credit rules, automatic pre-check scope, five-step review checklist, and local development tests for Crossreview. For the overview and quick start, see [README.md](README.md).

## Public scope and checking existing work

Everything submitted is public on GitHub: submissions, reviews, and the project folders they link to. Use a public, fictional, or redacted example rather than confidential client, patient, pupil, or employer material, and take the same care with anything given to an AI. Submissions require a GitHub account and a public repository with a top-level README (`README.md` or `README.txt`); documents are welcome and code is not required.

Check existing work where it matters to your question: ask an AI assistant for tools (for a software build), prior research (for a research proposal), or published guidance (for a document). A software-catalogue search is not a condition of asking for feedback. For software, start with [GitHub repositories](https://github.com/search?type=repositories), [Hugging Face Spaces](https://huggingface.co/spaces), and relevant [models](https://huggingface.co/models) or [datasets](https://huggingface.co/datasets). Read documentation, licence, and evidence before deciding to use, adapt, or build; a match does not prove it works, and no match does not prove novelty.

You do not have to be an expert: a mathematician's project may need a lawyer's perspective, a chess player's a visual designer, or an astrophysicist's a medical professional. Review within what you can assess and state where your knowledge ends.

## Taking part

1. Prepare a public GitHub repository with a top-level README (`README.md` or `README.txt`). Open a [submission](https://github.com/NMAIResearch/crossreview/issues/new?template=submit-work.yml) with its public repository, claims, AI tools, and known problems (project domain and preferred supporting report are optional).
2. The automatic pre-check reads a copy without running code. The [review board](https://nmairesearch.com/crossreview/#queue) lists a submission once it passes pre-check and the author has enough review credit. If pre-check fails, fix the repo and edit or close-and-reopen the submission to re-run (do not open a new submission).
3. Pick a project on the [review board](https://nmairesearch.com/crossreview/#queue) (or [open submissions on GitHub](https://github.com/NMAIResearch/crossreview/issues?q=is%3Aissue+is%3Aopen+label%3Asubmission), which includes unready ones) and open a [Start a review](https://github.com/NMAIResearch/crossreview/issues/new?template=start-review.yml) notice. Multiple reviewers may participate. To review with an AI agent, copy the line under the project on the board and give it to your agent; it follows [these steps](docs/review.txt).
4. Follow [the rubric](RUBRIC.md), then [post your review](https://github.com/NMAIResearch/crossreview/issues/new?template=post-review.yml) with one supporting report and close your notice. Choose either the short [human report](review-templates/HUMAN_REPORT.md) or the detailed [agent report](review-templates/AGENT_REPORT.md) (not both). Self-described domain experience is context only, not a verified credential or automatic weight.

## Supporting reports and review credit

An author's preference for a human report, agent report, or either guides reviewers without guaranteeing availability or changing the evidence standard; either report earns credit.

- **Human report:** short, general questions on what you tried, what worked, what was confusing, and what stays unchecked (one-line answers and `"not tried"` are welcome).
- **Agent report:** observable actions, evidence locations, actual checks, failures, and model/instruction provenance. An agent account is not independent verification by itself; an AI from a different company than the submission's tools is better, though still not alone independent. Disclose if you helped build the work.

Both accompany claim verdicts, evidence, later amendments, and unchecked scope (submitted as text or a public redacted link). Crossreview does not verify report authorship, provenance fields, or linked content; review quality remains human judgement.

**Review credit:** Your first submission needs no earlier review; each later submission needs a review of another author's submission. If no open submission by another author has passed the pre-check, or you have reviewed them all, you owe no review. A review clears your oldest submission that waits, or all of them if it leaves nothing for you to review. Open submissions that passed the pre-check count even while the board does not show them; [GitHub lists them all](https://github.com/NMAIResearch/crossreview/issues?q=is%3Aissue+is%3Aopen+label%3Asubmission+label%3Aprecheck-passed).

A review earns credit if all of this is so:

- The submission is somebody else's, and its repository does not belong to your own GitHub account. What counts is the repository that had passed the pre-check when you opened your review; a later change of the address makes no difference.
- The submission has passed the pre-check at least once, and it was open when you opened your review. A review opened after the closing counts only if the author opens the submission again, even for a moment: GitHub keeps only the last time of closing. If the author closes it later, or it fails a later pre-check, you keep the credit.
- It names a report type. The first pass and the supporting report each have at least 14 letters or digits, and "What you did not check" has at least 8. HTML comments are not counted, as GitHub does not show them. One short line is enough.

Two kinds of review wait for a maintainer first, with the label `needs-maintainer-check`:

- Your GitHub account was less than 14 days old when you opened the review.
- You and the author have reviewed each other's work, and yours is the later review. The earlier one keeps its credit. The order is that of the issue numbers, and a review is never earlier than the submission it is about.

A maintainer can put any other review on hold too. A comment says why yours waits, and there is nothing you need to do. The maintainer reads the review and sets one of two labels: with `review-cleared` it counts, and with `review-disqualified` it earns nothing but stays public.

These rules stop easy tricks. They cannot show whether two accounts belong to two people.

The credit is worked out anew each time, from the issues as they stand, in the order of their numbers. Your closed submissions count, and a review finished later counts from its own number, but never before the submission it is about. A new submission by somebody else does not take a place away from you. A submission can wait again:

- if the review behind it is deleted, marked as in progress, or edited so that it no longer counts or names another submission;
- if that review waits for a maintainer, or a maintainer rules it out;
- if the submission you reviewed is deleted or loses its label;
- if an older submission by another author is reopened, or passes the pre-check only later;
- if an older issue, your own included, becomes a submission later.

Each GitHub account counts by itself. Duplicate reviews of one submission earn one credit (even across report types); an open Start a review notice earns none. Credit is not an endorsement of the review. If an open review does not count, a comment explains why. The board shows counts of distinct accounts whose review counts, and open Start a review notices (a notice is declared activity, not proof work is underway; missing API data shows as unavailable).

## What the checks cover

The pre-check reads files and never runs submitted code. The result applies to the recorded commit of the default branch; later repository changes require another check.

These stop your submission until you fix them:

- no README at the top level
- text that looks like a key: selected patterns for AWS, GitHub, OpenAI, Anthropic, Google and Slack keys, and private key blocks
- a committed environment file such as `.env` or `.env.local`; templates ending in `.example`, `.sample`, `.template` or `.dist` may stay, but they are searched for keys
- a Python file that does not parse
- hidden text-direction characters
- more than 20,000 files

These are only a warning:

- no licence file at the top level
- no tests found
- a JSON file that does not parse
- a file over 50 MB

It reads these file types, up to 2 MB a file: `.py`, `.js`, `.ts`, `.tsx`, `.jsx`, `.json`, `.md`, `.txt`, `.yml`, `.yaml`, `.toml`, `.cfg`, `.ini`, `.sh`, `.html`, `.css`, `.rs`, `.go`, `.java`, `.rb`, `.php`, `.c`, `.h`, `.cpp`, `.cs`, `.swift`, `.kt`, `.sql` and `.env`. In `.ipynb`, `.csv`, `.pem` and `.key` files, in files without an ending, and in folders named `dist` or `build`, it looks for keys and nothing else. It leaves out `node_modules`, `venv`, `.venv` and `__pycache__`. PDF, Word, spreadsheet and image contents are not read. The report on your submission names the file types and folders that were not read.

The key patterns do not look for personal information. The check does not inspect LFS content, establish security or privacy, or judge whether claims are correct.

Credit and pre-check labels are refreshed by GitHub Actions. API failures cannot establish a new pass. Maintainers can investigate and moderate suspicious submissions and reviews. No automated reviewer decides the substantive verdict.

## Review steps

Use alongside [RUBRIC.md](RUBRIC.md), keeping first-pass review before reading the author's reasoning or earlier reviews (reviewer judgements, not automated passes):

1. **Purpose and behaviour:** compare stated purpose against files, examples, and observed behaviour; name the commit reviewed.
2. **Evidence:** follow citations to sources and separate observation from inference; a matching quote alone is insufficient.
3. **Reproducibility:** check inputs, dependencies, commands, and expected results; run if safe and practical, else state why not (reading a script is not reproducing it).
4. **Existing work and added value:** compare with close alternatives and simple existing approaches; state search scope and unrun comparisons.
5. **Limits and next action:** name failures, missing checks, and safety/privacy/licence issues within assessed scope, and recommend one concrete next step (a limited review is not general assurance).

Record what was checked, evidence, unresolved questions, and unchecked scope using the rubric's claim verdicts.

## Development and local tests

Python standard library and Node are sufficient:

```sh
python3 -B -W error::ResourceWarning -m unittest discover -s tests -v
node tests/test_review_board.cjs
node tests/test_workflows.cjs
node tests/test_exchange_field.cjs
node tests/test_branching_field.cjs
```

Static site lives in `docs/` (served by GitHub Pages); issue forms and Actions provide the exchange; repository settings and labels stand in [SETUP.md](SETUP.md).
