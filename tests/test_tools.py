#!/usr/bin/env python3
"""Tests for the static pre-check and the review-credit rule."""

import html
import json
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import precheck  # noqa: E402
import reciprocity  # noqa: E402


def make_repo(files):
    tmp = tempfile.TemporaryDirectory()
    for rel, content in files.items():
        path = Path(tmp.name) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    return tmp


CLEAN = {"README.md": "# Demo\n", "LICENSE": "MIT\n", "app.py": "print('hi')\n",
         "tests/test_app.py": "def test_ok():\n    assert True\n", "data.json": '{"a": 1}'}


AWS = "AKIA" + "ABCDEFGHIJKLMNOP"
HEADER = "-----BEGIN PRIVATE " + "KEY-----"
KEY_TEXT = "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7bC0eF" * 2 + "\n"  # made up


class PrecheckTests(unittest.TestCase):
    def run_check(self, files):
        tmp = make_repo(files)
        self.addCleanup(tmp.cleanup)
        return precheck.check(tmp.name)

    def test_clean_repo_passes_without_warnings(self):
        result = self.run_check(CLEAN)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["warnings"], [])

    def test_missing_readme_fails(self):
        files = dict(CLEAN)
        del files["README.md"]
        self.assertEqual(self.run_check(files)["status"], "fail")

    def test_missing_licence_and_tests_only_warn(self):
        result = self.run_check({"README.md": "# x\n", "app.py": "x = 1\n"})
        self.assertEqual(result["status"], "pass")
        self.assertIn("no licence file at the top level", result["warnings"])
        self.assertIn("no tests found", result["warnings"])

    def test_leaked_key_fails(self):
        files = dict(CLEAN, **{"config.py": "KEY = 'AKIA" + "ABCDEFGHIJKLMNOP'\n"})
        result = self.run_check(files)
        self.assertEqual(result["status"], "fail")
        self.assertTrue(any("AWS access key" in f for f in result["failures"]))

    def test_committed_env_file_fails(self):
        result = self.run_check(dict(CLEAN, **{".env": "TOKEN=abc\n"}))
        self.assertTrue(any("environment file" in f for f in result["failures"]))

    def test_python_syntax_error_fails(self):
        result = self.run_check(dict(CLEAN, **{"bad.py": "def broken(:\n"}))
        self.assertTrue(any("Python does not parse: `bad.py`" in f for f in result["failures"]))

    def test_bad_json_is_a_warning(self):
        # Changed rule, 23 December 2026: this was a failure. Settings files with comments are JSON to their own tools.
        for name, text in (("bad.json", "{not json}"), ("tsconfig.json", '{\n  /* Bundler mode */\n  "strict": true\n}'),
                           ("deep.json", "[" * 200000)):
            with self.subTest(name=name):
                result = self.run_check(dict(CLEAN, **{name: text}))
                self.assertEqual(result["status"], "pass")
                self.assertTrue(any(f"JSON does not parse: `{name}`" in w for w in result["warnings"]))

    def test_json_with_a_byte_order_mark_is_fine(self):
        self.assertEqual(self.run_check(dict(CLEAN, **{"data.json": b'\xef\xbb\xbf{"a": 1}'}))["warnings"], [])

    def test_a_key_in_json_that_does_not_parse_still_fails(self):
        self.assertEqual(self.run_check(dict(CLEAN, **{"bad.json": "{// " + AWS + "\n}"}))["status"], "fail")

    def test_environment_templates_pass_but_are_searched_for_keys(self):
        for name in (".env.example", ".env.sample", ".env.template", ".env.dist", "app/.env.local.example"):
            with self.subTest(name=name):
                self.assertEqual(self.run_check(dict(CLEAN, **{name: "API_KEY=your-key-here\n"}))["failures"], [])
                self.assertEqual(self.run_check(dict(CLEAN, **{name: f"API_KEY={AWS}\n"}))["status"], "fail")
        for name in (".env", ".env.local", ".env.production", "app/.env"):
            with self.subTest(name=name):
                self.assertTrue(any("environment file" in f for f in self.run_check(dict(CLEAN, **{name: "A=b\n"}))["failures"]))

    def test_keys_are_found_where_they_often_leak(self):
        block = f"{HEADER}\n{KEY_TEXT}"
        for name, text in (("dist/app.js", AWS), ("build/config.py", AWS), ("analysis.ipynb", AWS), ("data.csv", AWS),
                           ("server.pem", block), ("server.key", block), ("id_rsa", block),
                           ("a.py", "t = 'github_pat_" + "11ABCDEFG0" * 6 + "'\n")):
            with self.subTest(name=name):
                result = self.run_check(dict(CLEAN, **{name: text}))
                self.assertEqual(result["status"], "fail")
                self.assertTrue(any(f"in `{name}`" in f for f in result["failures"]), result)

    def test_each_kind_of_key_is_found(self):
        mixed = "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7bC0eF3hJ6kL9n"
        for label, text in (("AWS access key", AWS), ("GitHub token", "ghp_" + mixed), ("GitHub fine-grained token", "github_pat_" + mixed),
                            ("OpenAI-style key", "sk-" + mixed), ("OpenAI-style key", "sk-proj-" + mixed[:20] + "-_" + mixed),
                            ("OpenAI-style key", "sk-" + "0f1e2d3c" * 4), ("Anthropic key", "sk-ant-api03-" + mixed),
                            ("Google API key", "AIza" + mixed[:35]), ("Slack token", "xoxb-" + "1234567890-" + mixed[:12]),
                            ("private key block", HEADER.replace("PRIVATE", "OPENSSH PRIVATE") + "\n" + KEY_TEXT)):
            with self.subTest(label=label, text=text[:9]):
                self.assertIn(label, precheck.keys_in(f"k = '{text}'"))

    def test_a_private_key_needs_key_text_after_its_header(self):
        # Changed rule, 23 December 2026: the header alone was a failure. Programs that read keys hold that line too.
        rsa = HEADER.replace("PRIVATE", "RSA PRIVATE")
        for name, text in (("line break", f"{HEADER}\n{KEY_TEXT}"), ("Windows line break", f"{HEADER}\r\n{KEY_TEXT}"),
                           ("written line break", f'K="{HEADER}\\n{KEY_TEXT}"'), ("indented", f"key: |\n    {HEADER}\n    {KEY_TEXT}"),
                           ("joined text", f'"{HEADER}\\n" +\n  "{KEY_TEXT}'), ("notebook", json.dumps([HEADER + "\n", KEY_TEXT], indent=1)),
                           ("locked", f"{rsa}\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,{'0A1B2C3D' * 4}\n\n{KEY_TEXT}"),
                           ("after a program line", f"if(k.indexOf('{HEADER}')!==0)throw 1;k='{HEADER}\\n{KEY_TEXT}'")):
            with self.subTest(name=name):
                self.assertEqual(precheck.keys_in(text), ["private key block"])
        footer, letters = HEADER.replace("BEGIN", "END"), "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        for name, text in (("header alone", HEADER), ("program line", f"if(e.indexOf('{HEADER}')!==0)throw new TypeError('no')"),
                           ("program line near an alphabet", f"if(e.indexOf('{HEADER}')!==0)throw 1;var a='{letters}'"),
                           ("header and footer near an alphabet", f"var b='{HEADER}',c='{footer}',a='{letters}'"),
                           ("filler", f'K="{HEADER}\\nYOUR_KEY\\n{footer}\\n"'), ("row of x", f"{HEADER}\n{'x' * 64}\n{footer}")):
            with self.subTest(name=name):
                self.assertEqual(precheck.keys_in(text), [])
                for file in ("dist/index.js", ".env.example"):
                    self.assertEqual(self.run_check(dict(CLEAN, **{file: text}))["failures"], [])

    def test_fillers_and_page_names_are_not_keys(self):
        for text in ("sk-" + "x" * 40, "sk-proj-" + "x" * 40, "ghp_" + "x" * 36, "AKIA" + "X" * 16, "AKIA" + "IOSFODNN7EXAMPLE",
                     "https://example.com/sk-some-long-page-title-about-memory-chips-2026", "sk-put-your-own-api-key-here-before-you-start",
                     "xoxb-your-token-here", "xoxb-your-bot-token", "xoxb-" + "x" * 12 + "-" + "x" * 24,
                     "sk-ant-api03-your-anthropic-api-key-here"):
            with self.subTest(text=text):
                self.assertEqual(precheck.keys_in(text), [])
        self.assertEqual(precheck.keys_in("sk-" + "x" * 40 + "\nAKIA" + "X" * 16 + "\n" + AWS), ["AWS access key"])

    def test_long_runs_of_prefixes_do_not_stall_the_check(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import precheck; "
                "[precheck.keys_in(p * (precheck.MAX_SCAN_BYTES // len(p))) for p in "
                "('sk-', 'sk-ant-', 'xoxb-', '-----BEGIN PRIVATE ' + 'KEY-----', '-----BEGIN PRIVATE ' + 'KEY-----' + ' ' * 300)]")
        subprocess.run([sys.executable, "-B", "-c", code, str(ROOT / "tools")], check=True, timeout=30)

    def test_files_in_dist_and_build_count_towards_the_limit(self):
        crowd = {f"dist/{number}.js": "x" for number in range(9)}
        with patch.object(precheck, "MAX_FILES", len(CLEAN) + len(crowd)):
            self.assertEqual(self.run_check(dict(CLEAN, **crowd))["failures"], [])
            result = self.run_check(dict(CLEAN, **crowd, **{"dist/z.js": AWS}))
        self.assertTrue(any("too large to pre-check" in failure for failure in result["failures"]), result)

    def test_generated_folders_and_data_are_searched_only_for_keys(self):
        result = self.run_check(dict(CLEAN, **{"dist/bundle.json": "{not json}", "build/old.py": "def broken(:\n",
                                               "dist/page.html": "\u202e", "names.csv": "\u202bshalom\u202c"}))
        self.assertEqual((result["failures"], result["warnings"]), ([], []))

    def test_notes_say_what_was_not_read(self):
        result = self.run_check(dict(CLEAN, **{"a.pdf": b"%PDF", "b.pdf": b"%PDF", "tool": b"\x7fELF\0", "node_modules/x/index.js": AWS,
                                               "big.md": b"a" * (precheck.MAX_SCAN_BYTES + 1)}))
        notes = "\n".join(result["info"])
        self.assertEqual(result["status"], "pass")
        self.assertIn("files: 9,", notes)
        self.assertIn("read: 4; searched only for keys: 1", notes)
        self.assertIn("file types not read: `.pdf` 2, `no ending` 1", notes)
        self.assertIn("folders left out: `node_modules`", notes)
        self.assertIn("not read (over 2 MB): `big.md`", notes)

    def test_names_cannot_write_in_the_report(self):
        report = precheck.markdown(self.run_check(dict(CLEAN, **{"src/__init__.py": "def broken(:\n",
                                                                 "x\n\n**Pre-check: pass**\n`@someone`.py": "def broken(:\n"})))
        self.assertIn("`src/__init__.py`", report)
        self.assertEqual([line for line in report.splitlines() if line.startswith("**")], ["**Pre-check: fail**"])
        self.assertIn("`x??**Pre-check: pass**??@someone?.py`", report)

    def test_a_long_report_fits_in_one_comment(self):
        files = {f"{'d' * 120}/{'e' * 120}/{i}.py": "def broken(:\n" for i in range(300)}
        files.update({f"{'d' * 120}/{'e' * 120}/{i}.json": "{" for i in range(300)})
        report = precheck.markdown(self.run_check(dict(CLEAN, **files)))
        self.assertIn("- and 250 more", report)
        self.assertLess(len(report), 60000)

    def test_bidi_control_fails(self):
        result = self.run_check(dict(CLEAN, **{"trick.py": "x = 1  # \u202e hidden\n"}))
        self.assertTrue(any("text-direction" in f for f in result["failures"]))

    def test_symlink_is_not_followed(self):
        tmp = make_repo(CLEAN)
        self.addCleanup(tmp.cleanup)
        outside = make_repo({"secret.py": "KEY = 'AKIA" + "ABCDEFGHIJKLMNOP'\n"})
        self.addCleanup(outside.cleanup)
        (Path(tmp.name) / "link.py").symlink_to(Path(outside.name) / "secret.py")
        self.assertEqual(precheck.check(tmp.name)["status"], "pass")

    def test_git_directory_is_skipped(self):
        files = dict(CLEAN, **{".git/config": "token = ghp_" + "a" * 36 + "\n"})
        self.assertEqual(self.run_check(files)["status"], "pass")

    def test_tool_does_not_flag_itself(self):
        result = precheck.check(ROOT)
        self.assertFalse(any("text-direction" in f for f in result["failures"]), result["failures"])

    def test_command_line_exit_codes(self):
        tmp = make_repo(CLEAN)
        self.addCleanup(tmp.cleanup)
        ok = subprocess.run([sys.executable, str(ROOT / "tools/precheck.py"), tmp.name, "--json"],
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(json.loads(ok.stdout)["status"], "pass")
        bad = subprocess.run([sys.executable, str(ROOT / "tools/precheck.py"), "/nonexistent/path"],
                             capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)


class CreditTests(unittest.TestCase):
    def test_first_submission_is_free(self):
        self.assertTrue(reciprocity.credit_status([2], [1], {})["ok"])

    def test_second_submission_needs_one_review(self):
        self.assertFalse(reciprocity.credit_status([2, 3], [1], {})["ok"])
        self.assertTrue(reciprocity.credit_status([2, 3], [1], {1: 4})["ok"])

    def test_second_submission_needs_none_when_there_is_nothing_to_review(self):
        self.assertTrue(reciprocity.credit_status([1, 2], [], {})["ok"])
        self.assertTrue(reciprocity.credit_status([1, 2], [3], {})["ok"])

    def test_no_submission_owes_nothing(self):
        status = reciprocity.credit_status([], [], {})
        self.assertEqual((status["ok"], status["eligible_submissions"]), (True, []))


def form(address, domain="_No response_", claims="1. It works."):
    return (f"### Project domain (optional)\n\n{domain}\n\n### Repository URL\n\n{address}\n\n"
            f"### What it claims to do\n\n{claims}\n\n### Preferred supporting report (optional)\n\nEither report")


class UrlTests(unittest.TestCase):
    def test_finds_repo_url_in_issue_form_body(self):
        self.assertEqual(reciprocity.parse_repo_url(form("https://github.com/some-user/my.project")),
                         "https://github.com/some-user/my.project")
        self.assertEqual(reciprocity.parse_repo_url(form("https://github.com/a/b").replace("\n", "\r\n")),
                         "https://github.com/a/b")

    def test_strips_git_suffix(self):
        self.assertEqual(reciprocity.parse_repo_url(form("https://github.com/a/b.git")), "https://github.com/a/b")

    def test_common_ways_to_paste_an_address_are_accepted(self):
        for address in ("https://github.com/me/work/", "https://github.com/me/work/tree/main",
                        "https://github.com/me/work/blob/main/README.md", "https://github.com/me/work?tab=readme-ov-file",
                        "https://github.com/me/work#readme", "https://github.com/me/work.git/", "http://github.com/me/work",
                        "https://www.github.com/me/work", "www.github.com/me/work", "github.com/me/work",
                        "https://GitHub.com/me/work", "<https://github.com/me/work>",
                        "https://github.com/me/work (see https://github.com/me/work/tree/main/docs"):
            with self.subTest(address=address):
                self.assertEqual(reciprocity.parse_repo_url(form(address)), "https://github.com/me/work")

    def test_an_address_elsewhere_in_the_form_is_never_checked(self):
        other = "https://github.com/other/library"
        for address in ("https://github.com/me/work/tree/main", "https://github.com/me/work?tab=readme-ov-file"):
            with self.subTest(address=address):
                self.assertEqual(reciprocity.parse_repo_url(form(address, domain=other, claims="Like " + other)),
                                 "https://github.com/me/work")
        for address in ("_No response_", "", "https://gitlab.com/me/work", "my project"):
            with self.subTest(address=address):
                self.assertIsNone(reciprocity.parse_repo_url(form(address, domain=other, claims="Like " + other)))
        self.assertIsNone(reciprocity.parse_repo_url("I made something like " + other))

    def test_two_different_addresses_in_the_box_are_not_guessed(self):
        self.assertIsNone(reciprocity.parse_repo_url(form("https://github.com/a/b https://github.com/c/d")))
        self.assertIsNone(reciprocity.parse_repo_url(form("https://github.com/a/b;x https://github.com/c/d")))

    def test_rejects_non_github_and_shell_text(self):
        for address in ("https://gitlab.com/a/b", "https://github.com/a/b;rm -rf /", "https://github.com/a/..",
                        "https://github.com/a/.git", "https://github.com/a", "https://github.com.example.com/a/b",
                        "https://gist.github.com/a/b", "https://example.com/https://github.com/a/b"):
            with self.subTest(address=address):
                self.assertIsNone(reciprocity.parse_repo_url(form(address)))
        self.assertIsNone(reciprocity.parse_repo_url(""))
        self.assertIsNone(reciprocity.parse_repo_url(None))

    def test_letters_that_only_look_like_i_s_and_k_are_not_read_as_them(self):
        for letter in "\u0130\u0131\u017f\u212a":
            for address in (f"http{letter}://github.com/me/work", f"https://github.com/me{letter}/work", f"https://github.com/me/work{letter}"):
                with self.subTest(address=ascii(address)):
                    self.assertIsNone(reciprocity.parse_repo_url(form(address)))
            self.assertIsNone(reciprocity.submission_number(f"http{letter}://github.com/owner/project/issues/12", "owner/project"))
            self.assertIsNone(reciprocity.submission_number(f"https://github.com/owner/project/i{letter}sues/12", "owner/project"))
        self.assertEqual(reciprocity.parse_repo_url(form("https://github.com/me/work/tree/caf\u00e9")), "https://github.com/me/work")

    def test_a_long_text_takes_no_longer_than_its_length_asks_for(self):
        # Going over all headings again for each of them takes many seconds here; going over them once takes a few hundredths of one.
        for again, label, wanted in (("Terms", "Problems you already know about", "x"), ("Supporting report", "Supporting report type", "Human report")):
            start = time.process_time()
            self.assertEqual(reciprocity.issue_field(f"### {again}\n" * 30000 + f"### {label}\n\n{wanted}", label), wanted)
            self.assertLess(time.process_time() - start, 2, label)


class WordsTests(unittest.TestCase):
    def test_readme_lists_what_the_check_reads(self):
        text = (ROOT / "DETAILS.md").read_text(encoding="utf-8").split("## What the checks cover")[1].split("\n## ")[0]
        known = precheck.TEXT_SUFFIXES | precheck.KEYS_ONLY_SUFFIXES | precheck.SKIP_DIRS | precheck.BUILT_DIRS
        for name in sorted((known | set(precheck.ENV_TEMPLATE_SUFFIXES)) - {"", ".git"}):
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", text)
        self.assertIn(f"{precheck.MAX_FILES:,} files", text)
        self.assertIn(f"{precheck.MAX_FILE_BYTES >> 20} MB", text)
        self.assertIn(f"{precheck.MAX_SCAN_BYTES >> 20} MB", text)

    def test_the_message_for_an_ai_is_the_same_in_both_places(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8").split("```text\n")[1].split("\n```")[0]
        page = re.search(r"<pre [^>]*>(.*?)</pre>", (ROOT / "docs/index.html").read_text(encoding="utf-8"), re.S).group(1)
        self.assertEqual(html.unescape(page).strip(), readme.strip())


if __name__ == "__main__":
    unittest.main()
