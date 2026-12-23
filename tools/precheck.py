#!/usr/bin/env python3
"""Static pre-check for a submitted repository. Reads files only; never runs them.

Usage:
  precheck.py DIRECTORY [--json]

Exit codes: 0 pass (warnings allowed), 1 fail, 2 usage error.
"""

import ast
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

MAX_FILES = 20000
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_SCAN_BYTES = 2 * 1024 * 1024
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__"}
BUILT_DIRS = {"dist", "build"}
MAX_LISTED = 50
MAX_NAME = 200
BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
TEXT_SUFFIXES = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".md", ".txt", ".yml", ".yaml", ".toml",
    ".cfg", ".ini", ".sh", ".html", ".css", ".rs", ".go", ".java", ".rb", ".php", ".c", ".h",
    ".cpp", ".cs", ".swift", ".kt", ".sql", ".env",
}
# These, files without an ending and files in BUILT_DIRS are searched for keys and nothing else.
KEYS_ONLY_SUFFIXES = {"", ".ipynb", ".csv", ".pem", ".key"}
ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist")
SECRET_PATTERNS = {
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "GitHub fine-grained token": re.compile(r"\bgithub_pat_[A-Za-z0-9_]{36,}\b"),
    # Sixteen letters or digits in a row tell a key from hyphenated words such as sk-some-long-page-title.
    # Each look ahead has a limit, so that a long run of prefixes cannot stall the check.
    "OpenAI-style key": re.compile(r"\bsk-(?=[A-Za-z0-9_-]{0,200}?[A-Za-z0-9]{16})(?:proj-)?[A-Za-z0-9_-]{32,}\b"),
    "Anthropic key": re.compile(r"\bsk-ant-(?=[A-Za-z0-9_-]{0,200}?[A-Za-z0-9]{16})[A-Za-z0-9_-]{32,}\b"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    # Slack tokens hold digits; fillers such as xoxb-your-token-here do not.
    "Slack token": re.compile(r"\bxox[abprs]-(?=[A-Za-z0-9-]{0,200}?[0-9])[A-Za-z0-9-]{10,}\b"),
    # Programs that read keys hold the header too. A key has its text soon after, with no program signs or footer between.
    "private key block": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"
                                    r"(?:(?!-----)[^(){}=]){0,300}?[A-Za-z0-9+/]{40}"),
}


def walk(root, skipped):
    """Yield regular files under root, not following symbolic links; note folders left out."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        skipped.update(d for d in dirnames if d in SKIP_DIRS - {".git"})
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                continue
            yield path


def quoted(name):
    """Show a name from the submitted repository as plain text in a Markdown code span."""
    clean = "".join(ch if ch.isprintable() and ch != "`" else "?" for ch in name)
    return f"`{clean if len(clean) <= MAX_NAME else '...' + clean[-MAX_NAME:]}`"


def is_env_template(name):
    return name.startswith(".env.") and name.endswith(ENV_TEMPLATE_SUFFIXES)


def keys_in(text):
    """Return the kinds of key found, passing over fillers such as sk-xxxx and AWS's documented EXAMPLE key."""
    def real(found):
        return len(set(found[-16:])) > 1 and not found.endswith("EXAMPLE")
    return [label for label, pattern in SECRET_PATTERNS.items()
            if any(real(found.group()) for found in pattern.finditer(text))]


def check(root):
    root = Path(root)
    failures, warnings, info = [], [], []
    files, built, skipped, unread = [], [], set(), Counter()
    for path in walk(root, skipped):
        if BUILT_DIRS.intersection(path.relative_to(root).parts[:-1]):
            built.append(path)
            continue
        files.append(path)
        if len(files) > MAX_FILES:
            failures.append(f"more than {MAX_FILES} files; too large to pre-check")
            break
    names = {p.relative_to(root).as_posix().lower() for p in files}

    if not any(n in names for n in ("readme.md", "readme", "readme.txt", "readme.rst")):
        failures.append("no README at the top level")
    if not any(n.startswith(("license", "licence", "copying")) for n in names):
        warnings.append("no licence file at the top level")
    if not any(re.search(r"(^|/)(tests?/|test_[^/]*\.py$|[^/]*_test\.py$|[^/]*\.test\.[jt]sx?$|[^/]*\.spec\.[jt]sx?$)", n) for n in names):
        warnings.append("no tests found")

    total = read = keys_only = 0
    for index, path in enumerate(files + built[:MAX_FILES]):
        rel = quoted(path.relative_to(root).as_posix())
        suffix = path.suffix.lower()
        in_built = index >= len(files)
        size = path.stat().st_size
        total += size
        if size > MAX_FILE_BYTES:
            warnings.append(f"large file: {rel} ({size} bytes)")
        environment = path.name == ".env" or path.name.startswith(".env.")
        template = is_env_template(path.name)
        if environment and not template and not in_built:
            failures.append(f"environment file committed: {rel}")
        if suffix not in TEXT_SUFFIXES | KEYS_ONLY_SUFFIXES and not environment:
            unread[suffix] += 1
            continue
        if size > MAX_SCAN_BYTES:
            info.append(f"not read (over {MAX_SCAN_BYTES >> 20} MB): {rel}")
            continue
        raw = path.read_bytes()
        if suffix == "" and not environment and b"\0" in raw:
            unread["no ending"] += 1
            continue
        text = raw.decode("utf-8-sig", errors="replace")
        for label in keys_in(text):
            failures.append(f"possible {label} in {rel}")
        if in_built or template or (suffix in KEYS_ONLY_SUFFIXES and not environment):
            keys_only += 1
            continue
        read += 1
        if any(ch in BIDI_CONTROLS for ch in text):
            failures.append(f"hidden text-direction characters in {rel}")
        if suffix == ".py":
            try:
                ast.parse(raw, filename=str(path))
            except (SyntaxError, ValueError) as exc:
                failures.append(f"Python does not parse: {rel} line {getattr(exc, 'lineno', '?')}")
        elif suffix == ".json":
            try:
                json.loads(text)
            except ValueError as exc:
                warnings.append(f"JSON does not parse: {rel} ({exc.msg}, line {exc.lineno})")
            except RecursionError:
                warnings.append(f"JSON does not parse: {rel} (nested too deeply)")

    summary = [f"files: {len(files) + len(built)}, {total} bytes; read: {read}; searched only for keys: {keys_only}"]
    if unread:
        kinds = ", ".join(f"{quoted(kind)} {count}" for kind, count in unread.most_common(20))
        summary.append(f"file types not read: {kinds}{' and others' if len(unread) > 20 else ''}")
    if skipped:
        summary.append(f"folders left out: {', '.join(quoted(name) for name in sorted(skipped))}")
    if len(built) > MAX_FILES:
        summary.append(f"files in dist or build not read: {len(built) - MAX_FILES}")
    info = summary + info
    return {"status": "fail" if failures else "pass", "failures": failures, "warnings": warnings, "info": info}


def markdown(result):
    lines = [f"**Pre-check: {result['status']}**", ""]
    for key, title in (("failures", "Must fix"), ("warnings", "Worth fixing"), ("info", "Notes")):
        if result[key]:
            lines.append(f"{title}:")
            lines.extend(f"- {item}" for item in result[key][:MAX_LISTED])
            if len(result[key]) > MAX_LISTED:
                lines.append(f"- and {len(result[key]) - MAX_LISTED} more")
            lines.append("")
    lines.append("This check reads files only. It never runs submitted code and does not judge whether the work is correct.")
    return "\n".join(lines)


def main(argv):
    if len(argv) < 2 or not Path(argv[1]).is_dir():
        print(__doc__.strip(), file=sys.stderr)
        return 2
    result = check(argv[1])
    print(json.dumps(result, indent=2) if "--json" in argv else markdown(result))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
