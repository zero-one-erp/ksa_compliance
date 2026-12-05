#!/usr/bin/env python3
"""ZerOne standards checker (stdlib only).

Authored in zero-one-erp/zerone_erpnext standards/checks/zstd_check.py and delivered
byte-for-byte into each participating repo as .zerone/standards/zstd_check.py by the
standards generator. Do not edit a delivered copy: change the source and regenerate.

Subcommands (exit 0 = pass, 1 = violation, 2 = usage/config error):
  block        generated AGENTS.md block / CLAUDE.md head intact; instruction files within budget
  ratchet      findings vs a baseline that may only shrink
  digits       Western digits 0-9 only (D-20261128-2): no Arabic-Indic digit, Arabic-locale formatting without Latin
               digits or local digit converter in shipped source; the manifest's one allowlist; a shrink-only baseline
  suppressions new suppression comments must carry a reason
  retired      added lines must not reference registered retired layers; with --repo it also runs cross-repo
  cross-repo   no workflow checks out or fetches another zero-one-erp repository's source (D-20261115-8)
  pr-body      PR description has the mandatory sections and no AI attribution
  baselines    baselines present on the base are not deleted, emptied, swapped or grown
  generated-unchanged  generated artifacts unchanged vs base (CI runs it on every branch except standards/sync)
  contracts    this repo's stable contract fixtures match its producer files; a changed fixture links consumer PRs
  surface      unregistered whitelisted methods / boot keys / cross-repo references, for `ratchet --tool generic`
  registry     (standards home) no stale "in flux" reference; a stable contract made in flux or removed is acknowledged

Failure output is ASCII-safe on purpose.
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys

BEGIN = "<!-- BEGIN ZERONE-STANDARDS "
END = "<!-- END ZERONE-STANDARDS -->"
CBEGIN = "<!-- BEGIN ZERONE-STANDARDS-CLAUDE "
CEND = "<!-- END ZERONE-STANDARDS-CLAUDE -->"
MARKER_RE = re.compile(r"^<!-- BEGIN ZERONE-STANDARDS v=(\S+) src=sha256:([0-9a-f]{64}) body=sha256:([0-9a-f]{64}) -->$")
CMARKER_RE = re.compile(r"^<!-- BEGIN ZERONE-STANDARDS-CLAUDE v=(\S+) src=sha256:([0-9a-f]{64}) -->$")
STAMP = ".zerone/standards/stamp.json"
INSTRUCTION_NAMES = ("AGENTS.override.md", "AGENTS.md")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".tox"}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def asc(s: str) -> str:
    return s.encode("ascii", "backslashreplace").decode("ascii")


def read_bytes(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


# --------------------------------------------------------------------------- block

def split_block(text: str, begin: str, end: str):
    """Return (before, marker_line, body, after) or None when no block. Raises ValueError on broken markers."""
    nb, ne = text.count(begin), text.count(end)
    if nb == 0 and ne == 0:
        return None
    if nb != 1 or ne != 1:
        raise ValueError("expected exactly one BEGIN and one END marker, found %d/%d" % (nb, ne))
    i = text.index(begin)
    j = text.index(end)
    if j < i:
        raise ValueError("END marker before BEGIN marker")
    line_end = text.index("\n", i)
    marker = text[i:line_end]
    body = text[line_end + 1:j]
    after = text[j + len(end):]
    return text[:i], marker, body, after


def body_hash(body: str) -> str:
    return sha256(body.encode("utf-8"))


def instruction_chains(root: str):
    """Yield (dir, total_bytes, files) for every directory holding an instruction file: Codex concatenates
    root -> cwd, one file per directory (AGENTS.override.md wins over AGENTS.md), and truncates the total."""
    per_dir = {}
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for name in INSTRUCTION_NAMES:
            if name in files:
                per_dir[os.path.relpath(d, root)] = os.path.join(d, name)
                break
    for rel in sorted(per_dir):
        parts = [] if rel == "." else rel.split(os.sep)
        chain = []
        for k in range(len(parts) + 1):
            key = os.sep.join(parts[:k]) or "."
            if key in per_dir:
                chain.append(per_dir[key])
        total = sum(os.path.getsize(p) for p in chain)
        yield rel, total, chain


def check_block(root: str, stamp: dict | None = None) -> list[str]:
    errs: list[str] = []
    if stamp is None:
        raw = read_bytes(os.path.join(root, STAMP))
        if raw is None:
            return ["missing %s (run the standards generator)" % STAMP]
        stamp = json.loads(raw)
    lim = stamp["limits"]
    agents_path = os.path.join(root, "AGENTS.md")
    raw = read_bytes(agents_path)
    if raw is None:
        errs.append("missing AGENTS.md")
    else:
        text = raw.decode("utf-8")
        try:
            parts = split_block(text, BEGIN, END)
        except ValueError as e:
            parts = None
            errs.append("AGENTS.md: %s" % e)
        else:
            if parts is None:
                errs.append("AGENTS.md: generated block missing (markers not found)")
        if parts:
            _, marker, body, _ = parts
            m = MARKER_RE.match(marker)
            if not m:
                errs.append("AGENTS.md: malformed BEGIN marker")
            else:
                v, src, bh = m.groups()
                actual = body_hash(body)
                if actual != bh:
                    errs.append("AGENTS.md: block edited by hand (body sha256 %s != marker %s)" % (actual[:12], bh[:12]))
                if bh != stamp["agents_block_body_sha256"]:
                    errs.append("AGENTS.md: block does not match stamp.json (marker body %s, stamp %s)" % (bh[:12], stamp["agents_block_body_sha256"][:12]))
                if src != stamp["source_sha256"] or v != stamp["standards_version"]:
                    errs.append("AGENTS.md: marker version/source differ from stamp.json")
            blen = len((marker + "\n" + body).encode("utf-8"))
            if blen > lim["block_max_bytes"]:
                errs.append("AGENTS.md: generated block %d bytes > block_max_bytes %d" % (blen, lim["block_max_bytes"]))
        if len(raw) > lim["agents_md_budget_bytes"]:
            errs.append("AGENTS.md: %d bytes > budget %d (Codex truncates silently at %d; move history/reference to docs/)"
                        % (len(raw), lim["agents_md_budget_bytes"], lim["codex_project_doc_max_bytes"]))
    for rel, total, chain in instruction_chains(root):
        if total > lim["agents_chain_max_bytes"]:
            errs.append("instruction chain for %s: %d bytes > %d (%s)" % (rel, total, lim["agents_chain_max_bytes"],
                        ", ".join(os.path.relpath(p, root) for p in chain)))
    craw = read_bytes(os.path.join(root, "CLAUDE.md"))
    if craw is None:
        errs.append("missing CLAUDE.md (Claude Code loads AGENTS.md only when no CLAUDE.md exists; the generated CLAUDE.md imports it)")
    else:
        ctext = craw.decode("utf-8")
        try:
            cparts = split_block(ctext, CBEGIN, CEND)
        except ValueError as e:
            cparts = None
            errs.append("CLAUDE.md: %s" % e)
        else:
            if cparts is None:
                errs.append("CLAUDE.md: generated head missing")
        if cparts:
            before, marker, body, after = cparts
            if before.strip():
                errs.append("CLAUDE.md: content above the generated head")
            if sha256((marker + "\n" + body + CEND).encode("utf-8")) != stamp["claude_head_sha256"]:
                errs.append("CLAUDE.md: generated head edited or stale (must import @AGENTS.md exactly as generated)")
            if len(after.encode("utf-8")) > lim["claude_md_repo_section_max_bytes"]:
                errs.append("CLAUDE.md: repo section %d bytes > %d (relocate generic rules into AGENTS.md; keep only Claude-specific lines)"
                            % (len(after.encode("utf-8")), lim["claude_md_repo_section_max_bytes"]))
    if os.path.exists(os.path.join(root, "AGENTS.override.md")):
        errs.append("AGENTS.override.md at the repo root replaces AGENTS.md for Codex (generated block invisible); remove it")
    for wf, src in sorted(stamp.get("workflow_copies", {}).items()):
        got = read_bytes(os.path.join(root, wf))
        want_b = read_bytes(os.path.join(root, src))
        if got is not None and got != want_b:
            errs.append("%s differs from its delivered template %s (workflow copies must stay identical; "
                        "re-copy it in a reviewed PR)" % (wf, src))
    for rel, want in sorted(stamp.get("files", {}).items()):
        got = read_bytes(os.path.join(root, rel))
        if got is None:
            errs.append("missing generated file %s" % rel)
        elif sha256(got) != want:
            errs.append("generated file %s edited by hand or stale" % rel)
    return errs


def generated_parts(text_agents: str | None, text_claude: str | None) -> tuple[str, str]:
    a = c = ""
    if text_agents:
        parts = split_block(text_agents, BEGIN, END)
        a = (parts[1] + "\n" + parts[2]) if parts else ""
    if text_claude:
        parts = split_block(text_claude, CBEGIN, CEND)
        c = (parts[1] + "\n" + parts[2]) if parts else ""
    return a, c


def check_generated_unchanged(root: str, base: str) -> list[str]:
    """Generated artifacts may change only on the distributor's standards/sync branch (CI skips this check there).
    Makes a consistent hand forgery (block + marker + stamp edited together) fail in a normal PR. The adoption PR
    (the base has no stamp and no generated block yet: the repo is not on the standards, and its own workflow is
    the PR's anyway) brings them in; `block` checks them, and erpnext's `standards_gen.py --check` compares them with
    the generator."""
    def at_base(rel):
        try:
            return git(root, "show", "%s:%s" % (base, rel))
        except RuntimeError:
            return None

    def now(rel):
        b = read_bytes(os.path.join(root, rel))
        return None if b is None else b.decode("utf-8")
    errs = []
    a0, c0 = generated_parts(at_base("AGENTS.md"), at_base("CLAUDE.md"))
    a1, c1 = generated_parts(now("AGENTS.md"), now("CLAUDE.md"))
    if at_base(STAMP) is None and not a0 and not c0:
        return []
    if a0 != a1:
        errs.append("AGENTS.md: generated block changed outside the standards/sync branch")
    if c0 != c1:
        errs.append("CLAUDE.md: generated head changed outside the standards/sync branch")
    stamp_now = now(STAMP)
    if at_base(STAMP) != stamp_now:
        errs.append("%s changed outside the standards/sync branch" % STAMP)
    if stamp_now:
        for rel in sorted(json.loads(stamp_now).get("files", {})):
            if at_base(rel) != now(rel):
                errs.append("generated file %s changed outside the standards/sync branch" % rel)
    return errs


# --------------------------------------------------------------------------- git helpers

def git(root: str, *args: str) -> str:
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), asc(r.stderr.strip())))
    return r.stdout


def added_lines(root: str, base: str | None, staged: bool, context: int = 0):
    """Yield (path, lineno, text, prev_added) for every added line. prev_added = the line just above when that line
    is itself added in this diff, else "" (an old unrelated line cannot vouch for a new one)."""
    args = ["diff", "--no-color", "--no-ext-diff", "-U%d" % context]
    if staged:
        args.append("--cached")
    elif base:
        args.append("%s...HEAD" % base)
    else:
        raise RuntimeError("need --base-ref or --staged")
    out = git(root, *args)
    path = None
    lineno = 0
    prev = ""
    for line in out.splitlines():
        if line.startswith("+++ "):
            p = line[4:]
            path = None if p == "/dev/null" else (p[2:] if p.startswith("b/") else p)
            continue
        if line.startswith("--- ") or line.startswith("diff --git") or line.startswith("index "):
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            lineno = int(m.group(1)) if m else 0
            prev = ""
            continue
        if path is None:
            continue
        if line.startswith("+"):
            yield path, lineno, line[1:], prev
            prev = line[1:]
            lineno += 1
        elif line.startswith("-"):
            continue
        else:
            prev = ""
            lineno += 1


def added_files(root: str, base: str | None, staged: bool) -> list[str]:
    """Paths added, copied or renamed (new side) in the diff."""
    args = ["diff", "--no-color", "--name-only", "--diff-filter=ACR", "-M"]
    args += ["--cached"] if staged else ["%s...HEAD" % base]
    return [p for p in git(root, *args).splitlines() if p]


# --------------------------------------------------------------------------- suppressions

SUPPRESSION_RE = re.compile(
    r"(\bnoqa\b"                                   # ruff/flake8, line (# noqa[: X]) and file level (# ruff: noqa, # flake8: noqa)
    r"|\btype:\s*ignore|\bpyright:\s*(ignore|basic)|\bmypy:\s*(ignore-errors|disable-error-code)"
    r"|\bpylint:\s*disable|\bnosec\b|\bnosemgrep\b|\bpragma:\s*no\s*(cover|branch)"
    r"|\bvulture:\s*ignore|\bfmt:\s*(off|skip)"
    r"|\beslint-disable|\boxlint-disable|\bstylelint-disable|\bprettier-ignore|\bbiome-ignore|\bdeno-lint-ignore"
    r"|@ts-ignore|@ts-nocheck|@ts-expect-error|\bast-grep-ignore|\bjscpd:ignore|\bknip-ignore|\bc8\s+ignore|\bistanbul\s+ignore"
    r"|\bshellcheck\s+disable=|\bgitleaks:allow)", re.I)
REASON_RE = re.compile(r"\breason:\s*\S", re.I)


def _excluded(path: str, exclude) -> bool:
    return path.startswith(".zerone/standards/") or any(path.startswith(x) for x in exclude or ())


def check_suppressions(root: str, base: str | None, staged: bool, exclude=()) -> list[str]:
    errs = []
    for path, n, text, prev in added_lines(root, base, staged, context=1):
        if _excluded(path, exclude):
            continue
        if SUPPRESSION_RE.search(text) and not (REASON_RE.search(text) or REASON_RE.search(prev)):
            errs.append("%s:%d: new suppression without a reason (add 'reason: ...' on the same or previous line): %s"
                        % (path, n, asc(text.strip())[:160]))
    return errs


# --------------------------------------------------------------------------- retired layers

RETIRED_FIELDS = ("id", "old", "replacement", "reason_not_removed", "owner", "milestone", "deletion_evidence", "scan_repos", "status")


def validate_registry(reg: dict) -> list[str]:
    errs = []
    if reg.get("schema") != "zerone.retired-layers/v1":
        errs.append("retired registry: schema must be zerone.retired-layers/v1")
    seen = set()
    for i, e in enumerate(reg.get("entries", [])):
        where = "retired entry %d (%s)" % (i, e.get("id", "?"))
        for f in RETIRED_FIELDS:
            if f not in e or e[f] in ("", None, [], {}):
                errs.append("%s: missing %s" % (where, f))
        if e.get("id") in seen:
            errs.append("%s: duplicate id" % where)
        seen.add(e.get("id"))
        old = e.get("old") or {}
        if not (old.get("paths") or old.get("identifiers")):
            errs.append("%s: old.paths or old.identifiers required" % where)
        if e.get("status") not in ("migrating", "removed"):
            errs.append("%s: status must be migrating or removed" % where)
    return errs


def retired_patterns(reg: dict, repo: str | None):
    for e in reg.get("entries", []):
        if repo and e.get("scan_repos") and repo not in e["scan_repos"]:
            continue
        allow = tuple(e.get("allow_paths", []))
        for p in e["old"].get("paths", []):
            yield e["id"], re.compile(re.escape(p)), allow, p
        for ident in e["old"].get("identifiers", []):
            yield e["id"], re.compile(r"(?<![\w-])" + re.escape(ident) + r"(?![\w-])"), allow, ident


def check_retired(root: str, base: str | None, staged: bool, registry: str, repo: str | None, exclude=()) -> list[str]:
    raw = read_bytes(registry)
    if raw is None:
        return ["missing retired registry %s" % registry]
    reg = json.loads(raw)
    errs = validate_registry(reg)
    if errs:
        return errs
    pats = list(retired_patterns(reg, repo))
    if not pats:
        return []
    reg_rel = os.path.relpath(registry, root)
    for path in added_files(root, base, staged):
        if _excluded(path, exclude):
            continue
        for e in reg.get("entries", []):
            if repo and e.get("scan_repos") and repo not in e["scan_repos"]:
                continue
            allow = tuple(e.get("allow_paths", []))
            if any(path == a or path.startswith(a.rstrip("/") + "/") for a in allow):
                continue
            for p in e["old"].get("paths", []):
                if p in path:
                    errs.append("%s: new file at retired path of %s (%s, status %s)" % (path, e["id"], asc(p), e["status"]))
    for path, n, text, _ in added_lines(root, base, staged):
        if path == reg_rel or _excluded(path, exclude):
            continue
        for rid, rx, allow, label in pats:
            if any(path == a or path.startswith(a.rstrip("/") + "/") for a in allow):
                continue
            if rx.search(text):
                errs.append("%s:%d: new reference to retired layer %s (%s)" % (path, n, rid, asc(label)))
    return errs


# --------------------------------------------------------------------------- cross-repo source in workflows
# Owner D-20261115-8 (c1): cross-repo checks run ONLY in zerone_erpnext's integration gate, at the app commits the
# release locks pin (tools/gate/integration/). Every other repo tests its own side against the contract: no
# workflow of it may check out, clone or download another zero-one-erp repository's source. zerone_erpnext is the
# gate's home (and builds the images from the locks), so it is the one repo the rule does not scan.
CROSS_REPO_HOME = "zerone_erpnext"
WORKFLOW_DIRS = (".github/workflows", ".github/actions")
_NAME = r"([A-Za-z0-9_.-]+?)(?:\.git)?"
_ORG_REPO = r"zero-one-erp/" + _NAME
_END = r"(?=$|[\s\"'),;\]}])"
_VAR = r"(\$\{\{[^}]*\}\}|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?)"
CROSS_REPO_RES = (
    # a bare `zero-one-erp/<repo>` word anywhere (a checkout's repository in block or flow style, on its own line
    # under `repository: >-`, an env value a later `gh repo clone "$REPO"` reads); not a deep link (.../pull/12)
    re.compile(r"(?<![\w./@-])%s%s" % (_ORG_REPO, _END), re.I),
    # a git URL of a repository (not a deep link such as .../pull/12): clone, fetch, submodule, ls-remote, archive
    re.compile(r"(?:github\.com[:/]|git@github\.com:)%s%s" % (_ORG_REPO, _END), re.I),
    # source downloads: raw files, tarballs and the contents/git APIs
    re.compile(r"(?:raw\.githubusercontent\.com|codeload\.github\.com)/%s/" % _ORG_REPO, re.I),
    re.compile(r"repos/%s/(?:tarball|zipball|contents|git/)" % _ORG_REPO, re.I),
    re.compile(r"\bgh\s+repo\s+clone\s+[\"']?%s(?=$|[\s\"'])" % _ORG_REPO, re.I),
)
# The org's URL (or slug) with the repository from a variable: which repository it is cannot be read from the file.
VAR_REPO_RE = re.compile(r"(?:github\.com[:/]+|raw\.githubusercontent\.com/|codeload\.github\.com/|repos/|"
                         r"\bgh\s+repo\s+clone\s+[\"']?|(?<![\w./@-]))zero-one-erp/" + _VAR, re.I)
SELF_VARS = {"${{github.event.repository.name}}"}
# A variable (the org, its URL) then a literal zerone_<name>, on a line that fetches something.
VAR_ORG_RE = re.compile(_VAR + r"/(zerone_[A-Za-z0-9_.-]+?)(?:\.git)?(?=$|[\s\"'),;/])")
FETCH_RE = re.compile(r"\b(?:git\s+(?:clone|fetch|pull|ls-remote|archive|submodule|remote\s+add)|gh\s+(?:repo|api|release)|"
                      r"curl|wget)\b|https?://|git@", re.I)
# YAML keys read as keys, in block or flow style (`with: {repository: ...}`), quoted or not, with block scalars
# (`repository: >-` and the value on the next lines) and plain values continued on more-indented lines.
_KEY_RE = re.compile(r"(?:^|(?<=[\s{,\[]))([\"']?)(repository|uses)\1\s*:(?=\s|$)", re.I)
_BLOCK_SCALAR = re.compile(r"\A[|>][-+0-9]*\Z")
REPOSITORY_VALUE_RE = re.compile(r"\A(?:https?://github\.com/|git@github\.com:)?%s/?\Z" % _ORG_REPO, re.I)
OWNER_EXPR_RE = re.compile(r"\A\$\{\{\s*github\.repository_owner\s*\}\}/%s\Z" % _NAME, re.I)
EXPR_VALUE_RE = re.compile(r"\A\$\{\{(.*?)\}\}")
USES_RE = re.compile(r"\Azero-one-erp/%s(?:/[^@\s]*)?@" % _NAME, re.I)
SUBMODULE_URL_RE = re.compile(r"^\s*url\s*=\s*(.+?)\s*$", re.I)


def _workflow_files(root: str) -> list[str]:
    out = []
    for top in WORKFLOW_DIRS:
        base = os.path.join(root, top)
        if not os.path.isdir(base):
            continue
        for d, dirs, files in os.walk(base):
            dirs[:] = sorted(x for x in dirs if not os.path.islink(os.path.join(d, x)))
            for f in sorted(files):
                if f.endswith((".yml", ".yaml")):
                    out.append(os.path.relpath(os.path.join(d, f), root))
    return out


def _strip_comment(line: str) -> str:
    """The line without its YAML comment: a # at the start or after a blank, outside quotes."""
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'" and (i == 0 or line[i - 1] in " \t:[{,-"):
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1].strip()
    return value


def _flow_value(rest: str) -> str:
    """A flow-mapping value: up to the next , or closing bracket at depth 0 (outside quotes)."""
    depth, quote = 0, None
    for i, ch in enumerate(rest):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            if depth == 0:
                return rest[:i]
            depth -= 1
        elif ch == "," and depth == 0:
            return rest[:i]
    return rest


def yaml_key_values(text: str):
    """(line number, key, value) of every `repository:` and `uses:` key: _yaml_keys without the last line."""
    return [(n, key, value) for n, key, value, _ in _yaml_keys(text)]


def _yaml_keys(text: str):
    """(line number, key, value, last line of the value) of every `repository:` and `uses:` key, in block or flow style, its value read
    whole (a block scalar, or a plain value continued on more-indented lines, joined with spaces). Stdlib only: a
    small reader of the YAML forms a workflow can give a key's value in, not a full YAML parser."""
    lines = [_strip_comment(x) for x in text.splitlines()]
    for n, code in enumerate(lines):
        indent = len(code) - len(code.lstrip(" "))
        for m in _KEY_RE.finditer(code):
            before, rest = code[:m.start()], code[m.end():]
            flow = before.count("{") + before.count("[") > before.count("}") + before.count("]")
            value = (_flow_value(rest) if flow else rest).strip()
            last = n + 1
            if not value or _BLOCK_SCALAR.match(value):
                more = []
                for k, nxt in enumerate(lines[n + 1:], n + 2):
                    if nxt.strip() and len(nxt) - len(nxt.lstrip(" ")) <= indent:
                        break
                    if nxt.strip():
                        more.append(nxt.strip())
                        last = k
                value = " ".join(more)
            yield n + 1, m.group(2).lower(), _unquote(value), last


def _cross_msg(rel: str, n: int, other: str) -> str:
    return ("%s:%d: checks out or fetches zero-one-erp/%s's source; cross-repo checks run only in "
            "zerone_erpnext's integration gate at the release lock's commits (owner D-20261115-8): "
            "test this repo's own side against the contract instead" % (rel, n, asc(other)))


def _cross_workflow(rel: str, text: str, repo: str) -> list[str]:
    """The findings of one workflow or action file (one per line and repository)."""
    errs, seen, key_line = [], set(), {}

    def add(n, what, msg):
        if (n, what) not in seen:
            seen.add((n, what))
            errs.append(msg)
    for n, key, value, last in _yaml_keys(text):
        key_line.update({k: n for k in range(n + 1, last + 1)})
        if key == "repository":
            om = OWNER_EXPR_RE.match(value) or REPOSITORY_VALUE_RE.match(value)
            em = EXPR_VALUE_RE.match(value)
            if om:
                if om.group(1).lower() != repo.lower():
                    add(n, om.group(1).lower(), _cross_msg(rel, n, om.group(1)))
            elif em and em.group(1).strip() != "github.repository":
                add(n, "expr", "%s:%d: checks out a repository named by an expression (%s); only this repository "
                               "(github.repository) may be checked out (owner D-20261115-8)" % (rel, n, asc(em.group(1).strip())))
        elif key == "uses":
            um = USES_RE.match(value)
            if um and um.group(1).lower() != repo.lower():
                add(n, um.group(1).lower(), "%s:%d: runs zero-one-erp/%s's action or workflow, which is that repository's "
                                            "source; cross-repo checks run only in zerone_erpnext's integration gate "
                                            "(owner D-20261115-8)" % (rel, n, asc(um.group(1))))
    for i, line in enumerate(text.splitlines(), 1):
        code = _strip_comment(line)
        if not code.strip():
            continue
        i = key_line.get(i, i)  # a value's continuation line counts as its key's line
        for other in sorted({m.group(1) for rx in CROSS_REPO_RES for m in rx.finditer(code)}):
            if other.lower() != repo.lower():
                add(i, other.lower(), _cross_msg(rel, i, other))
        for m in VAR_REPO_RE.finditer(code):
            if "".join(m.group(1).split()) not in SELF_VARS:
                add(i, "var", "%s:%d: fetches a zero-one-erp repository named by a variable (%s); only this repository "
                              "may be checked out (owner D-20261115-8)" % (rel, i, asc(m.group(1))))
        if FETCH_RE.search(code):
            for m in VAR_ORG_RE.finditer(code):
                if m.group(2).lower() != repo.lower():
                    add(i, m.group(2).lower(), _cross_msg(rel, i, m.group(2)))
    return errs


def _cross_submodules(root: str, repo: str) -> list[str]:
    """.gitmodules entries of another zero-one-erp repository (its URL, or ../<repo> beside this one)."""
    raw = read_bytes(os.path.join(root, ".gitmodules"))
    if raw is None:
        return []
    errs = []
    for n, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
        m = SUBMODULE_URL_RE.match(line)
        if not m:
            continue
        url = _unquote(m.group(1))
        hit = re.search(r"zero-one-erp/%s/?\Z" % _NAME, url, re.I) or re.match(r"\A\.\./%s/?\Z" % _NAME, url)
        if hit and hit.group(1).lower() != repo.lower():
            errs.append("%s:%d: a git submodule of zero-one-erp/%s (that repository's source in this one's checkouts); "
                        "cross-repo checks run only in zerone_erpnext's integration gate (owner D-20261115-8)"
                        % (".gitmodules", n, asc(hit.group(1))))
    return errs


def check_cross_repo(root: str, repo: str) -> list[str]:
    """Every place a workflow (or local action) checks out, fetches or runs another zero-one-erp repository's
    source, and every git submodule of one."""
    if not repo:
        return ["cross-repo: --repo names no repository"]
    if repo.lower() == CROSS_REPO_HOME:
        return []
    errs = []
    for rel in _workflow_files(root):
        raw = read_bytes(os.path.join(root, rel))
        if raw is not None:
            errs += _cross_workflow(rel, raw.decode("utf-8", "replace"), repo)
    return errs + _cross_submodules(root, repo)


# --------------------------------------------------------------------------- ratchet

def _line_text(root: str, path: str, line: int) -> str:
    try:
        with open(os.path.join(root, path), encoding="utf-8", errors="replace") as f:
            for i, t in enumerate(f, 1):
                if i == line:
                    return " ".join(t.split())
    except OSError:
        pass
    return ""


def _rel(root: str, p: str) -> str:
    p = os.path.normpath(p)
    if os.path.isabs(p):
        p = os.path.relpath(p, os.path.abspath(root))
    return p.replace(os.sep, "/")


def parse_findings(tool: str, raw: str, root: str) -> list[tuple[str, str, int]]:
    """Normalise a tool's machine output to (rule, path, line). The tools themselves do the analysis."""
    out = []
    if tool == "generic":
        for line in raw.splitlines():
            if line.strip():
                cols = line.split("\t")
                rule, path, ln = cols[:3]
                key = cols[3].strip() if len(cols) > 3 else ""
                out.append((rule, _rel(root, path), int(ln), key) if key else (rule, _rel(root, path), int(ln)))
        return out
    if tool == "vulture":  # vulture has no JSON output; its line format is stable
        for line in raw.splitlines():
            m = re.match(r"^(.*?):(\d+): (.*?) \(\d+% confidence\)", line)
            if m:
                out.append((m.group(3).split("'")[0].strip(), _rel(root, m.group(1)), int(m.group(2))))
        return out
    data = json.loads(raw or "null") or []
    if tool == "ruff":
        out = [(d["code"] or "syntax", _rel(root, d["filename"]), d["location"]["row"]) for d in data]
    elif tool == "shellcheck":
        items = data.get("comments", []) if isinstance(data, dict) else data
        out = [("SC%s" % d["code"], _rel(root, d["file"]), d["line"]) for d in items]
    elif tool == "semgrep":
        out = [(d["check_id"].rsplit(".", 1)[-1], _rel(root, d["path"]), d["start"]["line"]) for d in data.get("results", [])]
    elif tool == "stylelint":
        for f in data:
            for w in f.get("warnings", []):
                out.append((w.get("rule", "?"), _rel(root, f["source"]), w.get("line", 0)))
    elif tool == "gitleaks":
        out = [(d["RuleID"], _rel(root, d["File"]), d.get("StartLine", 0)) for d in data]
    else:
        raise ValueError("unknown tool %s" % tool)
    return out


PAIR = "pair:"


def fingerprints(root: str, findings) -> dict[str, int]:
    """Line-number independent: rule | path | hash(normalised source line), so moving code does not churn the
    baseline. A generic finding with a 4th column (rule B's caller->callee symbol pair) is fingerprinted by that pair
    instead (rule | path | pair:<caller>><callee>): editing or moving the line that makes the call is not a new
    finding; a second reference from the same module counts up."""
    fps: dict[str, int] = {}
    for f in findings:
        rule, path, line = f[:3]
        if len(f) > 3 and f[3]:
            fp = "%s|%s|%s%s" % (rule, path, PAIR, f[3])
        else:
            fp = "%s|%s|%s" % (rule, path, sha256(_line_text(root, path, line).encode())[:12])
        fps[fp] = fps.get(fp, 0) + 1
    return dict(sorted(fps.items()))


def _allowed(fp: str, entries: dict) -> int:
    """How many of fingerprint `fp` a baseline allows. A pair fingerprint not yet in a baseline written before pair
    fingerprints existed (rule|path|<line hash>) is allowed the sum of that baseline's line-hash entries with the same
    rule and path: the one-time migration, which keeps every baselined finding (per rule and path) and adds none."""
    n = entries.get(fp, 0)
    if n or ("|" + PAIR) not in fp:
        return n
    head = fp.split("|" + PAIR, 1)[0] + "|"
    return sum(v for k, v in entries.items() if k.startswith(head) and not k[len(head):].startswith(PAIR)
               and "|" not in k[len(head):])


def baseline_doc(tool: str, version: str, fps: dict[str, int]) -> str:
    doc = {"schema": "zerone.baseline/v1", "tool": tool, "tool_version": version,
           "total": sum(fps.values()), "entries": fps}
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def compare_baseline(current: dict[str, int], base: dict[str, int]) -> list[str]:
    errs = []
    for fp, n in current.items():
        if n > _allowed(fp, base):
            errs.append("new finding not in baseline: %s (x%d)" % (asc(fp), n - _allowed(fp, base)))
    return errs


def baseline_growth(head: dict, prev: dict) -> list[str]:
    errs = []
    he, pe = head.get("entries", {}), prev.get("entries", {})
    for fp, n in he.items():
        if n > _allowed(fp, pe):
            errs.append("baseline grew: %s (%d -> %d); baselines may only shrink" % (asc(fp), _allowed(fp, pe), n))
    return errs


BASELINE_DIR = ".zerone/baselines"


def _load_baseline(raw: str, where: str) -> dict:
    doc = json.loads(raw)
    if (not isinstance(doc, dict) or doc.get("schema") != "zerone.baseline/v1" or not isinstance(doc.get("entries"), dict)
            or not all(isinstance(v, int) and v > 0 for v in doc["entries"].values())
            or doc.get("total") != sum(doc["entries"].values())):
        raise ValueError("%s: not a valid zerone.baseline/v1 document (schema, entries, positive counts, total)" % where)
    return doc


def check_baselines(root: str, base: str) -> list[str]:
    """Baselines are protected: every baseline on the base must still exist and be valid, and may only shrink
    (per fingerprint: no new fingerprint, no higher count). Deleting one would silently switch its ratchet off."""
    errs = []
    names = [p for p in git(root, "ls-tree", "-r", "--name-only", base, "--", BASELINE_DIR).splitlines() if p.endswith(".json")]
    for rel in sorted(names):
        prev = _load_baseline(git(root, "show", "%s:%s" % (base, rel)), "%s at %s" % (rel, base[:12]))
        raw = read_bytes(os.path.join(root, rel))
        if raw is None:
            errs.append("%s deleted: that ratchet would stop running (restore it; shrink it with ratchet --write)" % rel)
            continue
        try:
            head = _load_baseline(raw.decode("utf-8"), rel)
        except (ValueError, json.JSONDecodeError) as e:
            errs.append(str(e))
            continue
        errs += ["%s: %s" % (rel, e) for e in baseline_growth(head, prev)]
        if head.get("tool") != prev.get("tool"):
            errs.append("%s: tool changed from %s to %s" % (rel, prev.get("tool"), head.get("tool")))
    return errs


def cmd_ratchet(a) -> int:
    root = a.root
    raw = open(a.input, encoding="utf-8").read() if a.input != "-" else sys.stdin.read()
    fps = fingerprints(root, parse_findings(a.tool, raw, root))
    bpath = os.path.join(root, a.baseline)
    braw = read_bytes(bpath)
    if a.write:
        if braw is not None:
            old = json.loads(braw)["entries"]
            fps = {k: min(v, _allowed(k, old)) for k, v in fps.items() if _allowed(k, old)}
        os.makedirs(os.path.dirname(bpath) or ".", exist_ok=True)
        with open(bpath, "w", encoding="utf-8") as f:
            f.write(baseline_doc(a.tool, a.tool_version, fps))
        print("baseline written: %s (%d findings)%s" % (a.baseline, sum(fps.values()),
              "" if braw is None else " (shrink-only update)"))
        return 0
    if braw is None:
        print("FAIL ratchet: no baseline %s; create it with --write in a reviewed adoption PR" % a.baseline)
        return 1
    head = _load_baseline(braw.decode("utf-8"), a.baseline)
    errs = compare_baseline(fps, head["entries"])
    if a.base_ref:
        try:
            prev_raw = git(root, "show", "%s:%s" % (a.base_ref, a.baseline))
        except RuntimeError:
            print("NOTICE ratchet: %s is new in this change (not on %s): reviewer must confirm the adopted debt" % (a.baseline, a.base_ref))
        else:
            errs += baseline_growth(head, json.loads(prev_raw))
    fixed = head["total"] - sum(min(n, _allowed(fp, head["entries"])) for fp, n in fps.items())
    for e in errs:
        print("FAIL ratchet: " + e)
    if fixed and not errs:
        print("ratchet: %d baselined finding(s) fixed; shrink the baseline with --write" % fixed)
    print("ratchet %s: %d current, %d baselined, %d violation(s)" % (a.tool, sum(fps.values()), head["total"], len(errs)))
    return 1 if errs else 0


# --------------------------------------------------------------------------- digits (D-20261114-11, D-20261128-2)
# Western digits 0-9 in every language, everywhere; Arabic-Indic digits typed by a user are normalised on input by the
# ONE shared converter. What is scanned and the one allowlist (the shared converter of each language, the checker
# itself, tests, docs; generated output left out) are authored once in zerone_erpnext standards/manifest.json
# "digits" and delivered as the generated .zerone/standards/digits.json: no repo keeps its own list. Today's cases are
# the baseline .zerone/baselines/digits.json, fingerprinted like every ratchet, which may only shrink.

DIGITS_POLICY = ".zerone/standards/digits.json"
DIGITS_POLICY_SCHEMA = "zerone.digits-policy/v1"
DIGITS_BASELINE = ".zerone/baselines/digits.json"
DIGITS_RULES = ("digits-literal", "digits-ar-locale", "digits-local-converter", "digits-guarded-import")
DIGITS_PRINT_MAX = 200
_EAST = "\u0660-\u0669\u06f0-\u06f9"
EAST_DIGIT_RE = re.compile("[" + _EAST + "]")
# the same digits written as an escape (\u0660, \u{660}, \U00000660), a hex number, an HTML entity or a Unicode name
EAST_ESCAPE_RE = re.compile(r"\\[uU]\{?0*6[6fF][0-9]")
EAST_ENTITY_RE = re.compile(r"&#[xX]0*6[6fF][0-9];|&#(?:16(?:3[2-9]|4[01])|17(?:7[6-9]|8[0-5]));")
_CHARCODE = r"(?:charCodeAt|codePointAt|fromCharCode|fromCodePoint|\bord\s*\(|\bchr\s*\()"
EAST_CONVERTER_RES = (
    re.compile("[\u0660\u06f0]\\s*-\\s*[\u0669\u06f9]|\u0660\u0661\u0662|\u06f0\u06f1\u06f2"),  # a range or a run
    EAST_ESCAPE_RE,
    re.compile(r"\b0[xX]0*6[6fF][0-9]\b"),
    re.compile(r"\\N\{(?:EXTENDED )?ARABIC-INDIC DIGIT", re.I),
    # char-code arithmetic on the digits' decimal bases (1632, 1776) or the distance to "0" (1584, 1728)
    re.compile(_CHARCODE + r".{0,80}?\b(?:1632|1776|1584|1728)\b|\b(?:1632|1776|1584|1728)\b.{0,80}?" + _CHARCODE),
)
JS_LOCALE_CALL_RE = re.compile(r"\.toLocale(?:Date|Time)?String\s*\(|\bIntl\s*\.\s*(?:NumberFormat|DateTimeFormat)\s*\(")
PY_LOCALE_CALL_RE = re.compile(r"\b(?:format_[a-z_]+|Locale|Locale\s*\.\s*parse|parse_locale)\s*\(")
JS_AR_LOCALE_RE = re.compile(r"""(['"`])ar(?:[-_][A-Za-z0-9_-]*)?\\?\1""")
PY_AR_LOCALE_RE = re.compile(r"""(['"])ar(?:[-_@][A-Za-z0-9_@=-]*)?\1""")
DIGITS_CODE_EXT = (".py", ".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx", ".vue", ".html", ".htm", ".jinja", ".jinja2", ".j2")
DIGITS_JS_EXT = (".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx", ".vue", ".html", ".htm", ".jinja", ".jinja2", ".j2", ".json")
DIGITS_POLICY_KEYS = ("schema", "repo", "decisions", "extensions", "allow", "generated", "latin_markers", "baseline",
                      "shared_modules", "shared_functions")


def load_digits_policy(path: str) -> dict:
    raw = read_bytes(path)
    if raw is None:
        raise ValueError("no digits policy at %s (it is generated from zerone_erpnext standards/manifest.json "
                         "\"digits\": run the standards generator)" % path)
    doc = json.loads(raw)
    if not isinstance(doc, dict) or doc.get("schema") != DIGITS_POLICY_SCHEMA or any(k not in doc for k in DIGITS_POLICY_KEYS):
        raise ValueError("%s: not a %s document (%s)" % (path, DIGITS_POLICY_SCHEMA, ", ".join(DIGITS_POLICY_KEYS)))
    allow = doc["allow"]
    if not isinstance(allow, dict) or any(not isinstance(allow.get(k), list) for k in ("converters", "checker", "tests", "docs")):
        raise ValueError("%s: allow needs the lists converters, checker, tests and docs" % path)
    return doc


def _glob_hit(path: str, globs) -> bool:
    return any(fnmatch.fnmatchcase(path, g) for g in globs)


def digits_scope(path: str, policy: dict) -> str | None:
    """Why `path` is not scanned (generated, converter, checker, test, doc, kind), or None when it is."""
    allow = policy["allow"]
    if _glob_hit(path, policy["generated"]):
        return "generated"
    if path in [c["path"] for c in allow["converters"]]:
        return "converter"
    if path in allow.get("converter_tests", []):
        return "converter-test"
    if path in allow["checker"]:
        return "checker"
    if _glob_hit(path, allow["tests"]):
        return "test"
    if _glob_hit(path, allow["docs"]):
        return "doc"
    if not path.lower().endswith(tuple(policy["extensions"])):
        return "kind"
    return None


def _call_args(text: str, open_at: int, limit: int = 600) -> str:
    """The text between the bracket at `open_at` and its partner (or `limit` characters), across lines."""
    depth, i, end = 0, open_at, min(len(text), open_at + limit)
    while i < end:
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_at + 1:i]
        i += 1
    return text[open_at + 1:end]


def _po_msgstr_lines(text: str):
    """(line number, text) of every msgstr line and its continuation strings; msgid and comments are not shipped text."""
    in_str = False
    for n, line in enumerate(text.split("\n"), 1):
        s = line.lstrip()
        if s.startswith("msgstr"):
            in_str = True
            yield n, s
        elif s.startswith('"') and in_str:
            yield n, s
        else:
            in_str = False


def _twin_import_lines(node, modules: set):
    """Lines in an ast subtree that import a shared converter module: import / from-import, or by name through
    importlib.import_module, __import__, find_spec or frappe.get_attr."""
    for n in ast.walk(node):
        if isinstance(n, ast.ImportFrom) and n.module and not n.level:
            if n.module in modules or any("%s.%s" % (n.module, a.name) in modules for a in n.names):
                yield n.lineno
        elif isinstance(n, ast.Import) and any(a.name in modules for a in n.names):
            yield n.lineno
        elif isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            v = n.args[0].value
            if name in ("import_module", "__import__", "find_spec", "get_attr") and any(
                    v == m or v.startswith(m + ".") for m in modules):
                yield n.lineno


_TRY_NODES = (ast.Try,) + ((ast.TryStar,) if hasattr(ast, "TryStar") else ())


def guarded_twin_imports(text: str, modules) -> list[int]:
    """Imports of the shared Python converter that are guarded or have a fallback: inside a try with an except (in its
    body, else or a handler), in either branch of an if that has an else, or under contextlib.suppress. The twin is
    imported plainly, so a missing twin fails loudly before a save (D-20261128-2)."""
    modules = set(modules)
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    out = set()
    for node in ast.walk(tree):
        parts = []
        if isinstance(node, _TRY_NODES) and node.handlers:
            parts = node.body + node.orelse + node.handlers
        elif isinstance(node, ast.If) and node.orelse:
            parts = node.body + node.orelse
        elif isinstance(node, (ast.With, ast.AsyncWith)) and any(
                isinstance(i.context_expr, ast.Call) and (getattr(i.context_expr.func, "attr", None) == "suppress"
                                                         or getattr(i.context_expr.func, "id", None) == "suppress")
                for i in node.items):
            parts = node.body
        for part in parts:
            out.update(_twin_import_lines(part, modules))
    return sorted(out)


def _shared_function_res(policy: dict):
    names = [re.escape(f) for f in policy["shared_functions"]]
    if not names:
        return None, None
    alt = "|".join(names)
    py = re.compile(r"^\s*(?:async\s+)?def\s+(?:%s)\s*\(" % alt)
    js = re.compile(r"\bfunction\s*\*?\s*(?:%s)\s*\(|\b(?:const|let|var)\s+(?:%s)\s*=" % (alt, alt))
    return py, js


def scan_digits_text(path: str, text: str, policy: dict) -> list[tuple[str, str, int]]:
    """Findings (rule, path, line) of one scanned file. One finding per rule and line; a line that is a local
    converter is not counted again as a literal."""
    low = path.lower()
    markers = tuple(policy["latin_markers"])
    text = text.replace("\r\n", "\n").replace("\r", "\n")  # universal newlines, as the ratchet's line reader
    found: dict[tuple[str, int], None] = {}
    if low.endswith(".po"):
        for n, line in _po_msgstr_lines(text):
            if EAST_DIGIT_RE.search(line):
                found[("digits-literal", n)] = None
        return [(r, path, n) for r, n in found]
    lines = text.split("\n")
    code = low.endswith(DIGITS_CODE_EXT)
    own_py, own_js = _shared_function_res(policy)
    own = own_py if low.endswith(".py") else own_js
    for n, line in enumerate(lines, 1):
        if code and (any(rx.search(line) for rx in EAST_CONVERTER_RES) or (own is not None and own.search(line))):
            found[("digits-local-converter", n)] = None
        elif (EAST_DIGIT_RE.search(line) or EAST_ENTITY_RE.search(line)
              or (low.endswith(".json") and EAST_ESCAPE_RE.search(line))):
            found[("digits-literal", n)] = None
    if low.endswith(".py") and policy["shared_modules"]:
        for n in guarded_twin_imports(text, policy["shared_modules"]):
            found[("digits-guarded-import", n)] = None
    calls = []
    if low.endswith(DIGITS_JS_EXT):
        calls.append((JS_LOCALE_CALL_RE, JS_AR_LOCALE_RE))
    if low.endswith(".py"):
        calls.append((PY_LOCALE_CALL_RE, PY_AR_LOCALE_RE))
    for call_re, ar_re in calls:
        for m in call_re.finditer(text):
            args = _call_args(text, m.end() - 1)
            line_no = text.count("\n", 0, m.start()) + 1
            line = lines[line_no - 1] if line_no <= len(lines) else ""
            if ar_re.search(args) and not any(k in args or k in line for k in markers):
                found[("digits-ar-locale", line_no)] = None
    return sorted((r, path, n) for r, n in found)


def scan_digits(root: str, policy: dict) -> list[tuple[str, str, int]]:
    out = []
    for path in sorted(p for p in git(root, "ls-files", "-z").split("\0") if p):
        if digits_scope(path, policy) is not None:
            continue
        raw = read_bytes(os.path.join(root, path))
        if raw is None or b"\0" in raw[:8192]:
            continue
        out += scan_digits_text(path, raw.decode("utf-8", errors="replace"), policy)
    return out


DIGITS_HINT = {
    "digits-literal": "Arabic-Indic digit in shipped text: write Western 0-9 (D-20261128-2)",
    "digits-ar-locale": "Arabic-locale number/date formatting without Latin digits: add -u-nu-latn / numberingSystem: "
                        "'latn' (JS) or numbering_system='latn' (babel)",
    "digits-local-converter": "a local digit converter (or a local copy of the shared one): use the one shared "
                              "converter (westernDigits() in @zerone/patterns/format, or its Python twin)",
    "digits-guarded-import": "the shared Python converter imported with a guard or a fallback: import it plainly, no "
                             "try/except ImportError, no fallback branch, no local copy (a missing twin must fail loudly)",
}


DIGITS_HOME = "zerone_erpnext"   # the standards home: its policy is regenerated from its own manifest in any PR
DIGITS_SYNC_BRANCH = "standards/sync"


def _stamp_source(raw) -> str | None:
    try:
        return json.loads(raw).get("source_sha256") if raw else None
    except (ValueError, AttributeError):
        return None


def digits_policy_change(root: str, base_ref: str, policy: dict, env) -> tuple[str, str] | None:
    """None when the delivered policy is unchanged against the base (or new: an adoption, which its reviewer compares
    with the generator's output); else ("ok", why) for the standards home or a standards sync, ("fail", why) for any
    other change. The allowlist is authored only in zerone_erpnext standards/manifest.json: a repo's own PR may not
    widen, narrow or swap it, with or without its stamp hash (review of zerone_erpnext #304, should-fix 1)."""
    try:
        before = git(root, "show", "%s:%s" % (base_ref, DIGITS_POLICY))
    except RuntimeError:
        return None
    if json.loads(before) == policy:
        return None
    repo = (env.get("GITHUB_REPOSITORY") or "").rsplit("/", 1)[-1] or policy.get("repo")
    if repo == DIGITS_HOME and os.path.exists(os.path.join(root, "standards", "manifest.json")):
        return "ok", "the standards home regenerates it from its manifest (standards_gen.py --self-check checks it)"
    head_ref = env.get("GITHUB_HEAD_REF") or ""
    if not head_ref and env.get("GITHUB_EVENT_PATH"):
        try:
            with open(env["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
                head_ref = ((json.load(f).get("pull_request") or {}).get("head") or {}).get("ref") or ""
        except (OSError, ValueError, AttributeError):
            head_ref = ""
    try:
        old_src = _stamp_source(git(root, "show", "%s:%s" % (base_ref, STAMP)))
    except RuntimeError:
        old_src = None
    new_src = _stamp_source(read_bytes(os.path.join(root, STAMP)))
    if head_ref == DIGITS_SYNC_BRANCH and new_src and new_src != old_src:
        return "ok", "a standards sync (head %s, stamp regenerated from sources %s)" % (head_ref, new_src[:12])
    return "fail", ("%s changed against %s outside a standards sync (head branch %r, stamp sources %s): the allowlist "
                    "is authored only in zerone_erpnext standards/manifest.json \"digits\" and arrives only through the "
                    "standards sync PR (branch %s, regenerated stamp); restore it"
                    % (DIGITS_POLICY, base_ref[:12], head_ref, "unchanged" if new_src == old_src else "changed",
                       DIGITS_SYNC_BRANCH))


def check_digits(root: str, policy_path: str, baseline: str = DIGITS_BASELINE, base_ref: str | None = None,
                 write: bool = False, out=print, env=None) -> int:
    env = os.environ if env is None else env
    policy = load_digits_policy(policy_path)
    errs = []
    gh_repo = (env.get("GITHUB_REPOSITORY") or "").rsplit("/", 1)[-1]
    if gh_repo and gh_repo != policy["repo"]:
        errs.append("%s is the slice of %s, but this repository is %s (each repo gets its own slice from the "
                    "standards generator)" % (_rel(root, policy_path), policy["repo"], gh_repo))
    stamp_raw = read_bytes(os.path.join(root, STAMP))
    rel_policy = _rel(root, policy_path)
    if stamp_raw is not None and rel_policy == DIGITS_POLICY:
        want = json.loads(stamp_raw).get("files", {}).get(DIGITS_POLICY)
        if want != sha256(read_bytes(policy_path)):
            errs.append("%s differs from the generated policy in %s (the allowlist is authored only in zerone_erpnext "
                        "standards/manifest.json; regenerate, never edit)" % (DIGITS_POLICY, STAMP))
    if base_ref and rel_policy == DIGITS_POLICY:
        change = digits_policy_change(root, base_ref, policy, env)
        if change and change[0] == "ok":
            out("NOTICE digits: %s changed against %s: %s" % (DIGITS_POLICY, base_ref[:12], change[1]))
        elif change:
            errs.append(change[1])
    findings = scan_digits(root, policy)
    fps = fingerprints(root, findings)
    braw = read_bytes(os.path.join(root, baseline))
    if write:
        if braw is not None:
            old = _load_baseline(braw.decode("utf-8"), baseline)["entries"]
            fps = {k: min(v, _allowed(k, old)) for k, v in fps.items() if _allowed(k, old)}
        os.makedirs(os.path.dirname(os.path.join(root, baseline)) or ".", exist_ok=True)
        with open(os.path.join(root, baseline), "w", encoding="utf-8") as f:
            f.write(baseline_doc("digits", "zstd_check", fps))
        out("baseline written: %s (%d findings)%s" % (baseline, sum(fps.values()), "" if braw is None else " (shrink-only update)"))
        return 1 if errs else 0
    entries = {} if braw is None else _load_baseline(braw.decode("utf-8"), baseline)["entries"]
    new = {}
    for fp, n in fps.items():
        if n > _allowed(fp, entries):
            new[fp] = n - _allowed(fp, entries)
    shown = 0
    for rule, path, line in findings:
        fp = "%s|%s|%s" % (rule, path, sha256(_line_text(root, path, line).encode())[:12])
        if new.get(fp, 0) > 0:
            new[fp] -= 1
            shown += 1
            if shown <= DIGITS_PRINT_MAX:
                errs.append("%s %s:%d: %s" % (rule, path, line, DIGITS_HINT[rule]))
    if shown > DIGITS_PRINT_MAX:
        errs.append("... and %d more new finding(s)" % (shown - DIGITS_PRINT_MAX))
    if braw is None and shown:
        errs.append("no baseline %s: a repo adopting the check records today's cases with `digits --write` in its "
                    "reviewed adoption PR (D-20261128-2 step 5 lists them)" % baseline)
    if base_ref and braw is not None:
        try:
            prev_raw = git(root, "show", "%s:%s" % (base_ref, baseline))
        except RuntimeError:
            out("NOTICE digits: %s is new in this change (not on %s): the reviewer confirms the adopted cases" % (baseline, base_ref[:12]))
        else:
            errs += baseline_growth(_load_baseline(braw.decode("utf-8"), baseline), _load_baseline(prev_raw, baseline + " at base"))
    fixed = sum(entries.values()) - sum(min(n, _allowed(fp, entries)) for fp, n in fps.items())
    for e in errs:
        out("FAIL digits: " + asc(e))
    if fixed and not errs:
        out("digits: %d baselined case(s) fixed; shrink the baseline with `digits --write`" % fixed)
    out("digits %s: %d current, %d baselined, %d violation(s)" % (policy["repo"], len(findings), sum(entries.values()), len(errs)))
    return 1 if errs else 0


# --------------------------------------------------------------------------- contracts

CONTRACTS_SCHEMA = "zerone.contracts/v1"
CONTRACT_FIELDS = ("id", "title", "concept", "status", "producer", "consumers", "recipe")
_REF = r"(?:zerone_[a-z][a-z0-9_]*#\d+|lane [a-z0-9][a-z0-9-]*)"
CONTRACT_STATUS_RE = re.compile(r"^(?:stable|in flux: %s(?:, %s)*)$" % (_REF, _REF))
CONTRACT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SYMBOL_RE = re.compile(r"^(?:boot:[A-Za-z_]\w*|zerone_[a-z][a-z0-9_]*(?:\.[A-Za-z_*][\w*]*)+)$")
# a wildcard needs a whole literal module first: `zerone_x.api.*` registers a module's methods (and its submodules');
# `zerone_x.*` (the whole app) and `zerone_x.a*` (every module starting with a) are refused (#210 review should-fix 6)
GLOB_HEAD_RE = re.compile(r"^zerone_[a-z][a-z0-9_]*\.[A-Za-z_]\w*\.")
FIXTURE_DIR = ".zerone/contracts"
FIXTURE_SCHEMA = "zerone.contract-fixture/v1"
EXTRACT_KINDS = ("json-shape", "regex-lines", "schema-shape", "py-symbols")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FLUX_MAX_DAYS = 30
HOME_REGISTRY = "standards/contracts.json"
ENDPOINTS_REL = ".zerone/endpoints.json"
ENDPOINTS_SCHEMA = "zerone.endpoints/v1"


def symbol_problem(sym) -> str | None:
    """Why a producer symbol / endpoint match is not acceptable, or None. Dotted names need a module part
    (`zerone_x.mod`); `*` matches within one dotted segment and needs a whole literal module before it."""
    if not isinstance(sym, str) or not SYMBOL_RE.match(sym):
        return "boot:<key> or a dotted zerone_* name with a module part"
    if "*" in sym and (sym.startswith("boot:") or not GLOB_HEAD_RE.match(sym.split("*", 1)[0])):
        return "a wildcard needs a whole literal module part first (zerone_x.api.*, not zerone_x.* or zerone_x.a*)"
    return None


def _symbol_rx(sym: str):
    return re.compile("^" + ".".join(re.escape(seg).replace(r"\*", "[^.]*") for seg in sym.split(".")) + "$")


def symbol_covers(sym: str, name: str, exact: bool = False) -> bool:
    """A registered symbol covers `name` when it is that name, a dotted prefix of it (a module registers its methods:
    `zerone_x.api` covers `zerone_x.api.ping` but not `zerone_x.api_v2.ping`), or a glob matching it or a prefix.
    `exact` (a method open to guests): only the name itself, listed one by one, never a module or a glob."""
    if exact or sym.startswith("boot:") or name.startswith("boot:"):
        return sym == name
    if "*" not in sym:
        return name == sym or name.startswith(sym + ".")
    rx, parts = _symbol_rx(sym), name.split(".")
    return any(rx.match(".".join(parts[:i])) for i in range(1, len(parts) + 1))


def validate_contracts(doc: dict) -> list[str]:
    """Shape of standards/contracts.json (docs/contracts.md). A stable contract carries a fixture with an extractor; a
    contract in flux carries none (its fixture is left to the follow-up after the named PR or lane lands)."""
    if not isinstance(doc, dict) or doc.get("schema") != CONTRACTS_SCHEMA:
        return ["contracts: schema must be %s" % CONTRACTS_SCHEMA]
    errs, seen = [], set()
    for i, c in enumerate(doc.get("contracts", [])):
        if not isinstance(c, dict):
            errs.append("contract %d: not an object" % i)
            continue
        where = "contract %d (%s)" % (i, c.get("id", "?"))
        errs += ["%s: missing %s" % (where, f) for f in CONTRACT_FIELDS if c.get(f) in ("", None, [], {})]
        cid = c.get("id")
        if not isinstance(cid, str) or not CONTRACT_ID_RE.match(cid):
            errs.append("%s: id must be a lower-case slug" % where)
        elif cid in seen:
            errs.append("%s: duplicate id" % where)
        seen.add(cid)
        if not isinstance(c.get("status"), str) or not CONTRACT_STATUS_RE.match(c["status"]):
            errs.append("%s: status must be 'stable' or 'in flux: <repo>#<n>|lane <name>[, ...]'" % where)
        prod = c.get("producer") if isinstance(c.get("producer"), dict) else {}
        files = prod.get("files")
        if not str(prod.get("repo", "")).startswith("zerone_") or not isinstance(files, list) or not files \
                or not all(isinstance(x, str) and x for x in files):
            errs.append("%s: producer needs repo and files" % where)
            files = []
        for s in prod.get("symbols") or []:
            why = symbol_problem(s)
            if why:
                errs.append("%s: bad producer symbol %r (%s)" % (where, s, why))
        cons = c.get("consumers")
        if not isinstance(cons, list) or not all(isinstance(x, dict) and str(x.get("repo", "")).startswith("zerone_")
                                                 and isinstance(x.get("files"), list) and x["files"] for x in cons):
            errs.append("%s: consumers need repo and files" % where)
        fx = c.get("fixture")
        if c.get("status") != "stable":
            if fx not in (None, {}):
                errs.append("%s: a contract in flux has no fixture yet (add it in the follow-up)" % where)
            if not isinstance(c.get("flux_until"), str) or not DATE_RE.match(c["flux_until"]):
                errs.append("%s: a contract in flux needs flux_until YYYY-MM-DD (at most %d days ahead; "
                            "zstd_check.py registry fails after it)" % (where, FLUX_MAX_DAYS))
            continue
        if "flux_until" in c:
            errs.append("%s: flux_until is only for a contract in flux" % where)
        if not isinstance(fx, dict) or not isinstance(fx.get("path"), str) \
                or not re.match(r"^%s/[a-z0-9-]+\.json$" % re.escape(FIXTURE_DIR), fx["path"]):
            errs.append("%s: a stable contract needs fixture.path %s/<id>.json" % (where, FIXTURE_DIR))
            continue
        if "pending" in fx and (not isinstance(fx["pending"], str) or len(fx["pending"].strip()) < ACK_REASON_MIN):
            errs.append("%s: fixture.pending must say why the fixture is not in the producer repo yet (10+ characters)" % where)
        if "pending" in fx and (not isinstance(fx.get("pending_until"), str) or not DATE_RE.match(fx["pending_until"])):
            errs.append("%s: fixture.pending needs fixture.pending_until YYYY-MM-DD (at most %d days ahead; "
                        "zstd_check.py registry fails after it)" % (where, FLUX_MAX_DAYS))
        elif "pending_until" in fx and "pending" not in fx:
            errs.append("%s: fixture.pending_until is only for a pending fixture" % where)
        ex = fx.get("extract") if isinstance(fx.get("extract"), dict) else {}
        if ex.get("kind") not in EXTRACT_KINDS:
            errs.append("%s: fixture.extract.kind must be one of %s" % (where, ", ".join(EXTRACT_KINDS)))
        elif ex["kind"] == "json-shape" and ex.get("file") not in files:
            errs.append("%s: json-shape file must be one of the producer files" % where)
        elif ex["kind"] == "py-symbols" and (not isinstance(ex.get("symbols"), dict) or not ex["symbols"] or not all(
                f in files and f.endswith(".py") and isinstance(n, list) and n
                and all(isinstance(x, str) and re.match(r"^[A-Za-z_]\w*$", x) for x in n) for f, n in ex["symbols"].items())):
            errs.append("%s: py-symbols needs symbols {producer .py file: [top-level constants or functions]}" % where)
        elif ex["kind"] == "schema-shape" and (ex.get("file") not in files or ex.get("schema") not in files
                                              or not str(ex.get("schema", "")).endswith(".py")):
            errs.append("%s: schema-shape file (JSON) and schema (.py) must be producer files" % where)
        elif ex["kind"] == "regex-lines":
            if not isinstance(ex.get("files"), list) or not ex["files"] or not set(ex["files"]) <= set(files):
                errs.append("%s: regex-lines files must be producer files" % where)
            try:
                if not ex.get("pattern"):
                    raise re.error("empty")
                re.compile(ex["pattern"])
            except (re.error, TypeError) as e:
                errs.append("%s: regex-lines needs a valid pattern (%s)" % (where, e))
    return errs


def _kinds(shape) -> set:
    if isinstance(shape, dict):
        return {"object"}
    if isinstance(shape, list):
        return {"array"}
    return set(shape.split("|"))


def _union(a, b):
    if a == b:
        return a
    if isinstance(a, dict) and isinstance(b, dict):
        out = dict(a)
        for k, v in b.items():
            out[k] = _union(out[k], v) if k in out else v
        return dict(sorted(out.items()))
    if isinstance(a, list) and isinstance(b, list):
        return [_union(a[0], b[0])] if a and b else (a or b)
    return "|".join(sorted(_kinds(a) | _kinds(b)))


def json_shape(value):
    """The structure of a JSON document without its values: object keys, array element shapes, scalar types. An
    object of two or more objects is an id-keyed map (modules, packages, ...): its entries collapse into one '<id>'
    shape, so adding or renaming an entry is content, while adding, removing or retyping a field is shape."""
    if isinstance(value, dict):
        if len(value) >= 2 and all(isinstance(v, dict) for v in value.values()):
            merged = None
            for v in value.values():
                s = json_shape(v)
                merged = s if merged is None else _union(merged, s)
            return {"<id>": merged}
        return {k: json_shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        merged = None
        for v in value:
            s = json_shape(v)
            merged = s if merged is None else _union(merged, s)
        return [] if merged is None else [merged]
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    return "float" if isinstance(value, float) else "str"


_UNRESOLVED = object()


def _literal(node, env):
    """The JSON-able value of a constant expression (literals, tuples/lists/sets/dicts, `*OTHER` and names of earlier
    constants, re.compile("...") as its pattern); _UNRESOLVED for anything else. Read by AST: nothing is executed."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float, bool, type(None))):
        return node.value
    if isinstance(node, ast.Name):
        return env.get(node.id, _UNRESOLVED)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        out = []
        for e in node.elts:
            v = _literal(e.value if isinstance(e, ast.Starred) else e, env)
            if isinstance(e, ast.Starred) and isinstance(v, dict):
                v = list(v)  # *MAPPING: its keys
            if v is _UNRESOLVED or (isinstance(e, ast.Starred) and not isinstance(v, list)):
                return _UNRESOLVED
            out.extend(v if isinstance(e, ast.Starred) else [v])
        return sorted(out, key=json.dumps) if isinstance(node, ast.Set) else out
    if isinstance(node, ast.Dict):
        out = {}
        for k, v in zip(node.keys, node.values):
            kv, vv = (_literal(k, env) if k is not None else _UNRESOLVED), _literal(v, env)
            if not isinstance(kv, str) or vv is _UNRESOLVED:
                return _UNRESOLVED
            out[kv] = vv
        return dict(sorted(out.items()))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("frozenset", "set", "tuple", "list") \
            and len(node.args) == 1 and not node.keywords:
        v = _literal(node.args[0], env)
        if not isinstance(v, list):
            return _UNRESOLVED
        return sorted(set(v), key=json.dumps) if "set" in node.func.id else v
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        a, b = _literal(node.left, env), _literal(node.right, env)
        return sorted(set(a) | set(b), key=json.dumps) if isinstance(a, list) and isinstance(b, list) else _UNRESOLVED
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "compile" \
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "re" and node.args:
        return _literal(node.args[0], env)
    return _UNRESOLVED


def schema_constants(text: str) -> dict:
    """The module-level UPPER_CASE constants of a schema module that resolve to literals: the declared keys,
    optional keys, statuses and kinds the validator holds the document to."""
    env = {}
    for node in ast.parse(text).body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if len(targets) == 1 and isinstance(targets[0], ast.Name) and re.match(r"^_?[A-Z][A-Z0-9_]*$", targets[0].id):
                v = _literal(node.value, env)
                if v is not _UNRESOLVED:
                    env[targets[0].id] = v
    return dict(sorted(env.items()))


def _function_surface(fn, consts: dict) -> dict:
    """A function's contract surface: its signature, the keys of the dicts it returns (a dict literal returned, or the
    variable it returns: its dict literal and `var["k"] =` keys; a key that is a module constant counts as its
    value), and the command-line flags and sub-commands it declares (argparse add_argument / add_parser)."""
    def key(k):
        if isinstance(k, ast.Constant) and isinstance(k.value, str):
            return k.value
        if isinstance(k, ast.Name) and isinstance(consts.get(k.id), str):
            return consts[k.id]
        return None

    out = {"args": ast.unparse(fn.args)}
    nodes = list(ast.walk(fn))
    returned = {n.value.id for n in nodes if isinstance(n, ast.Return) and isinstance(n.value, ast.Name)}
    keys, flags, hashed = set(), set(), set()
    for node in nodes:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "sha256":
            hashed |= {key(k) for a in node.args for d in ast.walk(a) if isinstance(d, ast.Dict) for k in d.keys} - {None}
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
            keys |= {key(k) for k in node.value.keys} - {None}
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            t = node.targets[0]
            if isinstance(t, ast.Name) and t.id in returned and isinstance(node.value, ast.Dict):
                keys |= {key(k) for k in node.value.keys} - {None}
            elif isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id in returned and key(t.slice):
                keys.add(key(t.slice))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
            lits = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if node.func.attr == "add_argument":
                flags |= set(lits)
            elif node.func.attr == "add_parser" and lits:
                flags.add("command:" + lits[0])
    if keys:
        out["returns"] = sorted(keys)
    if flags:
        out["flags"] = sorted(flags)
    if hashed:
        out["hashes"] = sorted(hashed)
    return out


def py_symbols(text: str, names: list) -> dict:
    """The named top-level constants (their literal value) and functions (_function_surface) of a module."""
    tree = ast.parse(text)
    consts = schema_constants(text)
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
            out[node.name] = _function_surface(node, consts)
    for n in names:
        if n not in out and n in consts:
            out[n] = consts[n]
    missing = [n for n in names if n not in out]
    if missing:
        raise ValueError("not a top-level function or literal constant: %s" % ", ".join(missing))
    return dict(sorted(out.items()))


def _key_meet(a, b):
    """What two entries of one collection share: object keys present in both, scalars as '*'."""
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: _key_meet(a[k], b[k]) for k in sorted(set(a) & set(b))}
    if isinstance(a, list) and isinstance(b, list):
        return [_key_meet(a[0], b[0])] if a and b else (a or b)
    return a if a == b else "*"


def key_shape(value):
    """The keys every entry carries, without values or scalar types: an object's keys; an id-keyed map (two or more
    objects) and an array collapse to what all their entries share. A field only some entries have (an optional
    one such as status_reason) is not in it, so the last entry with it going is not a shape change; the schema
    module's constants declare the optional fields instead."""
    if isinstance(value, dict):
        if len(value) >= 2 and all(isinstance(v, dict) for v in value.values()):
            shapes = [key_shape(v) for v in value.values()]
            out = shapes[0]
            for sh in shapes[1:]:
                out = _key_meet(out, sh)
            return {"<id>": out}
        return {k: key_shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        shapes = [key_shape(v) for v in value]
        if not shapes:
            return []
        out = shapes[0]
        for sh in shapes[1:]:
            out = _key_meet(out, sh)
        return [out]
    return "*"


def extract_surface(root: str, extract: dict):
    """What a stable contract's fixture pins, computed from the producer's files in this tree."""
    if extract["kind"] == "schema-shape":
        raw, schema = read_bytes(os.path.join(root, extract["file"])), read_bytes(os.path.join(root, extract["schema"]))
        if raw is None or schema is None:
            raise ValueError("producer file %s missing" % (extract["file"] if raw is None else extract["schema"]))
        try:
            declared = schema_constants(schema.decode("utf-8"))
        except SyntaxError as e:
            raise ValueError("schema %s does not parse: %s" % (extract["schema"], e))
        return {"declared": declared, "keys": key_shape(json.loads(raw))}
    if extract["kind"] == "py-symbols":
        out = {}
        for rel, names in sorted(extract["symbols"].items()):
            raw = read_bytes(os.path.join(root, rel))
            if raw is None:
                raise ValueError("producer file %s missing" % rel)
            try:
                out[rel] = py_symbols(raw.decode("utf-8"), names)
            except SyntaxError as e:
                raise ValueError("%s does not parse: %s" % (rel, e))
            except ValueError as e:
                raise ValueError("%s: %s" % (rel, e))
        return out
    if extract["kind"] == "json-shape":
        raw = read_bytes(os.path.join(root, extract["file"]))
        if raw is None:
            raise ValueError("producer file %s missing" % extract["file"])
        return json_shape(json.loads(raw))
    rx = re.compile(extract["pattern"])
    out = {}
    for rel in extract["files"]:
        raw = read_bytes(os.path.join(root, rel))
        if raw is None:
            raise ValueError("producer file %s missing" % rel)
        out[rel] = [" ".join(t.split()) for t in raw.decode("utf-8").splitlines() if rx.search(t)]
    return out


def fixture_doc(contract: dict, surface) -> str:
    doc = {"schema": FIXTURE_SCHEMA, "contract": contract["id"], "extract": contract["fixture"]["extract"],
           "surface": surface, "doc": "zero-one-erp/zerone_erpnext standards/docs/contracts.md"}
    if contract["fixture"].get("sample") is not None:
        doc["sample"] = contract["fixture"]["sample"]
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def load_contracts(path: str) -> dict:
    raw = read_bytes(path)
    if raw is None:
        raise ValueError("missing contracts registry %s" % path)
    doc = json.loads(raw)
    errs = validate_contracts(doc)
    if errs:
        raise ValueError("; ".join(errs))
    return doc


class Unreadable(Exception):
    """GitHub could not answer for this PR here (no access with this token, no such PR, no network, no gh)."""


# The local CI's evidence (zerone_server ops/ci, owner D-20261117-73): the job there has no token, so the host reads
# each linked PR's state on GitHub and its changed files from its own mirror (refs/pull/<n>/head) and hands the job
# this file; zstd_check then applies the same rules to it (consumer_ack, check_registry) and never runs gh.
EVIDENCE_ENV = "ZSTD_PR_EVIDENCE"
EVIDENCE_SCHEMA = "zerone.pr-evidence/v1"
EVIDENCE_MAX = 1 << 20
EVIDENCE_KEY = re.compile(r"\A(zerone_[a-z][a-z0-9_]{0,40})#([1-9][0-9]{0,6})\Z")
EVIDENCE_SHA = re.compile(r"\A[0-9a-f]{40}\Z")
EVIDENCE_FILES_MAX = 3000
EVIDENCE_ENTRY = {"state", "merged", "merged_at", "head", "files"}


def load_pr_evidence(path: str, root: str | None, repo: str | None) -> tuple[dict, dict]:
    """(prs, unreadable) from the local CI host's evidence file, or ValueError naming the first thing wrong. The file
    must be a regular file outside the checked-out tree (a file the PR commits is not evidence), made for this repo
    and for exactly the commit checked out here (HEAD), and every entry well formed: open and not merged, or closed
    (merged with a readable merged_at, or not merged); its head a commit sha; its files a list of repo paths. Nothing
    is filled in or defaulted."""
    import stat as _stat
    if root is None or repo is None:
        raise ValueError("the evidence needs this repo's root and name to be checked against")
    if not os.path.isabs(path):
        raise ValueError("%s is not an absolute path" % EVIDENCE_ENV)
    st = os.lstat(path)
    if not _stat.S_ISREG(st.st_mode):
        raise ValueError("%s is not a regular file" % EVIDENCE_ENV)
    if st.st_size > EVIDENCE_MAX:
        raise ValueError("the evidence file is larger than %d bytes" % EVIDENCE_MAX)
    top = os.path.realpath(root)
    if os.path.commonpath([os.path.realpath(path), top]) == top:
        raise ValueError("the evidence file lies inside the checked-out tree: only the CI host makes it")
    doc = json.loads(read_bytes(path) or b"")
    if not isinstance(doc, dict) or doc.get("schema") != EVIDENCE_SCHEMA:
        raise ValueError("the evidence file is not %s" % EVIDENCE_SCHEMA)
    extra = set(doc) - {"schema", "repo", "sha", "made", "made_by", "prs", "unreadable"}
    if extra:
        raise ValueError("the evidence file has unknown keys %s" % sorted(extra))
    if doc.get("repo") != repo:
        raise ValueError("the evidence is for %r, not %s" % (doc.get("repo"), repo))
    head = git(root, "rev-parse", "HEAD").strip()
    if doc.get("sha") != head:
        raise ValueError("the evidence is for commit %r, not the one checked out (%s)" % (doc.get("sha"), head))
    prs, unread = doc.get("prs"), doc.get("unreadable")
    if not isinstance(prs, dict) or not isinstance(unread, dict):
        raise ValueError("the evidence file needs `prs` and `unreadable` objects")
    for key, why in unread.items():
        if not EVIDENCE_KEY.match(key) or not isinstance(why, str) or not why.strip() or len(why) > 300:
            raise ValueError("unreadable entry %r is malformed" % key)
    out = {}
    for key, d in prs.items():
        bad = _evidence_entry_problem(key, d)
        if bad:
            raise ValueError("entry %r: %s" % (key, bad))
        if key in unread:
            raise ValueError("entry %r is both read and unreadable" % key)
        out[key] = {k: d[k] for k in EVIDENCE_ENTRY}
        out[key]["files"] = list(d["files"])
    return out, dict(unread)


def _evidence_entry_problem(key: str, d) -> str | None:
    if not EVIDENCE_KEY.match(key):
        return "not <zerone_repo>#<number>"
    if not isinstance(d, dict) or set(d) != EVIDENCE_ENTRY:
        return "not exactly %s" % ", ".join(sorted(EVIDENCE_ENTRY))
    if d["state"] not in ("open", "closed") or not isinstance(d["merged"], bool):
        return "odd state %r / merged %r" % (d["state"], d["merged"])
    if d["state"] == "open" and (d["merged"] or d["merged_at"] is not None):
        return "open but merged"
    if d["merged"] and _when(d["merged_at"]) is None:
        return "merged without a readable merged_at"
    if not d["merged"] and d["merged_at"] is not None:
        return "merged_at without merged"
    if not isinstance(d["head"], str) or not EVIDENCE_SHA.match(d["head"]):
        return "head is not a commit sha"
    f = d["files"]
    if not isinstance(f, list) or len(f) > EVIDENCE_FILES_MAX or \
            not all(isinstance(x, str) and x and not x.startswith("/") and "\n" not in x for x in f):
        return "files is not a list of repo paths"
    return None


class GitHubPRs:
    """Pull request state through the GitHub REST API (`gh api`; GH_TOKEN in CI). A run-local cache, no writes.
    With ZSTD_PR_EVIDENCE=<file> (the local CI host's evidence: load_pr_evidence) it answers ONLY from that file and
    never runs gh: a PR the file does not confirm is unreadable, and every PR is when the file is refused (fail
    closed). With ZSTD_PR_STATES=<file.json> ({"zerone_x#12": {"state": "open", "merged": false, "files": [...]}}; a
    missing key is unreadable) it answers from that file instead: offline tests and recorded runs."""

    def __init__(self, org: str = "zero-one-erp", root: str | None = None, repo: str | None = None):
        self.org, self.cache = org, {}
        self.evidence, self.evidence_unread, self.evidence_error, self.fixed = None, None, None, None
        ev = os.environ.get(EVIDENCE_ENV)
        if ev is not None:
            try:
                self.evidence, self.evidence_unread = load_pr_evidence(ev, root, repo)
            except (OSError, RuntimeError, ValueError, UnicodeDecodeError) as e:
                self.evidence_error = str(e)[:300] or e.__class__.__name__
            return
        path = os.environ.get("ZSTD_PR_STATES")
        self.fixed = json.loads(read_bytes(path) or b"{}") if path else None

    def _api(self, route: str, *extra: str):
        if os.environ.get(EVIDENCE_ENV) is not None:
            raise Unreadable("gh is never used with %s" % EVIDENCE_ENV)
        try:
            r = subprocess.run(["gh", "api", *extra, route], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            raise Unreadable("gh api failed to run (%s)" % e.__class__.__name__)
        if r.returncode != 0:
            m = re.search(r"HTTP (\d{3})", r.stderr or "")
            raise Unreadable("HTTP %s" % m.group(1) if m else "gh api exit %d" % r.returncode)
        return r.stdout if extra else json.loads(r.stdout)

    def pr(self, repo: str, n: int) -> dict:
        key = "%s#%d" % (repo, n)
        if key not in self.cache:
            if self.evidence_error is not None:
                raise Unreadable("the CI host's evidence file is refused: %s" % self.evidence_error)
            if self.evidence is not None:
                if key in self.evidence_unread:
                    raise Unreadable("the CI host could not confirm it: %s" % self.evidence_unread[key])
                if key not in self.evidence:
                    raise Unreadable("not in the CI host's evidence")
                self.cache[key] = self.evidence[key]
            elif self.fixed is not None:
                if key not in self.fixed:
                    raise Unreadable("not in ZSTD_PR_STATES")
                self.cache[key] = self.fixed[key]
            else:
                d = self._api("repos/%s/%s/pulls/%d" % (self.org, repo, n))
                self.cache[key] = {"state": d.get("state"), "merged": bool(d.get("merged")),
                                   "merged_at": d.get("merged_at"), "files": None}
        return self.cache[key]

    def files(self, repo: str, n: int) -> list:
        d = self.pr(repo, n)
        if d.get("files") is None:
            out = self._api("repos/%s/%s/pulls/%d/files?per_page=100" % (self.org, repo, n), "--paginate", "--jq", ".[].filename")
            d["files"] = [x for x in out.splitlines() if x.strip()]
        return d["files"]


ACK_REASON_MIN = 10
TOKEN_HINTS = {
    "app": "the Standards App token reads PRs of every contract repo, so there is no such PR",
    "job": "this job has only its own token, which reads this repo's PRs only: the Standards App key "
           "(vars.STANDARDS_APP_ID, secrets.STANDARDS_APP_PRIVATE_KEY) is not available to this workflow",
    "evidence": "the local CI job has no token and reads other repos' PRs only from its host's evidence file "
                "(zerone_server ops/ci/README.md); the reason above is the host's",
}


def _unreadable_hint() -> str:
    """Why GitHub did not answer, from ZSTD_TOKEN_SOURCE (set by the workflows: `app` = the minted Standards App token,
    `job` = the job's own token) or the local CI's evidence; elsewhere the generic reason."""
    if os.environ.get(EVIDENCE_ENV) is not None:
        return TOKEN_HINTS["evidence"]
    return TOKEN_HINTS.get(os.environ.get("ZSTD_TOKEN_SOURCE", ""), "no access with this token, or no such PR")


def _when(stamp):
    """An ISO 8601 time (git %cI, GitHub's merged_at) as an aware datetime, or None."""
    import datetime
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None


def _ack_refs(text: str, repo: str) -> list[int]:
    r = re.escape(repo)
    found = [int(m.group(1)) for m in re.finditer(r"(?<![\w-])(?:zero-one-erp/)?%s#(\d+)" % r, text)]
    found += [int(m.group(1)) for m in re.finditer(r"github\.com/zero-one-erp/%s/pull/(\d+)" % r, text)]
    return sorted(set(found))


def consumer_ack(text: str, repo: str, files: list, prs, since=None) -> tuple[bool, str]:
    """A consumer repo is covered by (a) a link to a PR of that repo (`zerone_x#12`, `zero-one-erp/zerone_x#12`, the
    PR URL) that GitHub confirms is open, or merged after `since` (the contract's last change on the base: an older
    merged PR cannot be the one made for this change), and changes at least one of the contract's files for that
    repo, or (b) `zerone_x: no change (<reason>)` whose reason (10+ characters) names one of those files (path or
    file name): the file someone looked at. A link that cannot be read here fails (fail closed)."""
    r = re.escape(repo)
    names = {f for f in files} | {f.rsplit("/", 1)[-1] for f in files}
    for m in re.finditer(r"(?<![\w-])%s: no change \(([^)]*)\)" % r, text):
        reason = m.group(1).strip()
        if len(reason) >= ACK_REASON_MIN and any(re.search(r"(?<![\w.-])%s(?![\w-])" % re.escape(x), reason) for x in names):
            return True, ""
    why = []
    for n in _ack_refs(text, repo):
        try:
            d = prs.pr(repo, n)
            if d.get("state") == "closed" and not d.get("merged"):
                why.append("%s#%d is closed without merging" % (repo, n))
                continue
            if d.get("state") not in ("open", "closed"):
                why.append("%s#%d has state %r" % (repo, n, d.get("state")))
                continue
            if d.get("state") == "closed" and since is not None:
                merged_at = _when(d.get("merged_at"))
                if merged_at is None:
                    why.append("%s#%d is merged but its merge time cannot be read" % (repo, n))
                    continue
                if merged_at <= since:
                    why.append("%s#%d was merged %s, before the contract's last change (%s): link the consumer PR made "
                               "for this change (open, or merged after it)" % (repo, n, d.get("merged_at"), since.isoformat()))
                    continue
            touched = set(prs.files(repo, n))
        except Unreadable as e:
            why.append("%s#%d cannot be read here (%s): %s" % (repo, n, e, _unreadable_hint()))
            continue
        if touched & set(files):
            return True, ""
        why.append("%s#%d changes none of the contract's %s files (%s)" % (repo, n, repo, ", ".join(files)))
    if not why:
        why.append("no link and no `no change` naming one of its files (%s)" % ", ".join(files))
    return False, "; ".join(why)


def check_contracts(root: str, repo: str, registry: str, base: str | None, body: str = "", write: bool = False,
                    prs=None) -> list[str]:
    """Rule A, for the contracts this repo produces. (1) Every producer file exists. (2) For each STABLE one, the
    committed fixture equals the surface extracted from the producer files now, so a PR that changes the surface must
    update the fixture in the same PR. (3) With a base: a fixture that existed on the base and changed must be
    acknowledged for every consumer repo other than this one, in the PR body or a commit message of the range."""
    doc = load_contracts(registry)
    prs = prs if prs is not None else GitHubPRs(root=root, repo=repo)
    errs = []
    changed, log, before = set(), "", {}
    if base:
        changed = set(git(root, "diff", "--name-only", "%s...HEAD" % base).splitlines())
        log = git(root, "log", "--format=%B", "%s..HEAD" % base)
        before = _base_contracts(root, base, os.path.relpath(registry, root))
    for c in doc.get("contracts", []):
        if c["producer"]["repo"] != repo:
            continue
        for rel in c["producer"]["files"]:
            if not os.path.exists(os.path.join(root, rel)):
                errs.append("contract %s: producer file %s does not exist (update standards/contracts.json first)" % (c["id"], rel))
        if c["status"] != "stable":
            continue
        fx = c["fixture"]
        try:
            want = fixture_doc(c, extract_surface(root, fx["extract"])).encode()
        except (ValueError, json.JSONDecodeError) as e:
            errs.append("contract %s: cannot extract the surface: %s" % (c["id"], e))
            continue
        fpath = os.path.join(root, fx["path"])
        got = read_bytes(fpath)
        if write:
            if got != want:
                os.makedirs(os.path.dirname(fpath), exist_ok=True)
                with open(fpath, "wb") as f:
                    f.write(want)
            continue
        if got is None:
            errs.append("contract %s: fixture %s missing (create it with zstd_check.py contracts --write-fixtures)" % (c["id"], fx["path"]))
            continue
        if got != want:
            errs.append("contract %s: the producer's surface changed but %s did not (run zstd_check.py contracts "
                        "--write-fixtures, then link a PR in each consumer repo: %s)"
                        % (c["id"], fx["path"], ", ".join(sorted({x["repo"] for x in c["consumers"]}))))
            continue
        if base and fx["path"] in changed:
            try:
                git(root, "cat-file", "-e", "%s:%s" % (base, fx["path"]))
            except RuntimeError:
                continue  # a new fixture registers the contract; no consumer relied on it yet
            since = _when(git(root, "log", "-1", "--format=%cI", base, "--", fx["path"]).strip())
            errs += _acks(c, "changed (%s)" % fx["path"], {repo}, body + "\n" + log, prs,
                          also=(before.get(c["id"]) or {}).get("consumers"), since=since)
    return errs


def _base_contracts(root: str, base: str, rel: str) -> dict:
    """The registry's contracts on the base by id ({} when it is not there or not JSON)."""
    try:
        prev = json.loads(git(root, "show", "%s:%s" % (base, rel)))
    except (RuntimeError, json.JSONDecodeError):
        return {}
    return {c.get("id"): c for c in prev.get("contracts", []) if isinstance(c, dict)}


def _acks(c: dict, what: str, skip: set, text: str, prs, also=None, since=None) -> list[str]:
    """Each consumer repo of `c`, plus `also` (the base's consumers: a PR cannot shed a consumer and its ack together,
    #210 review should-fix 1), other than `skip` and the producer, needs its acknowledgement."""
    prs = prs if prs is not None else GitHubPRs()
    errs = []
    consumers = [x for x in list(c["consumers"]) + list(also or []) if isinstance(x, dict) and isinstance(x.get("files"), list)]
    for cons in sorted({x.get("repo") for x in consumers} - skip - {c["producer"]["repo"]}):
        files = sorted({f for x in consumers if x.get("repo") == cons for f in x["files"]})
        ok, why = consumer_ack(text, cons, files, prs, since)
        if not ok:
            errs.append("contract %s %s: acknowledge %s in the PR body or a commit message: its PR (`%s#<n>`, open or "
                        "merged after the contract's last change, changing one of its files) or `%s: no change (<reason "
                        "naming the file you checked>)`; "
                        "%s" % (c["id"], what, cons, cons, cons, why))
    return errs


# ---- the registry itself: nothing "in flux" that has landed; no stable contract dropped without its consumers

FLUX_RE = re.compile(r"in flux: ((?:%s)(?:, %s)*)" % (_REF, _REF))
NOTE_UNTIL_RE = re.compile(r"^\W{0,3}until (\d{4}-\d{2}-\d{2})\b")  # system-map.md: `in flux: zerone_x#12 until 2026-12-01`
LANE_DONE_RE = re.compile(r"^\W*(?:lane\s+)?(?:state|status)\W*:\W*(?:done|finished|merged|complete|closed)\b", re.I | re.M)
LANE_PR_RE = re.compile(r"(?:github\.com/zero-one-erp/(zerone_[a-z][a-z0-9_]*)/pull/(\d+)|(?<![\w/-])(?:zero-one-erp/)?"
                        r"((?:zerone_)?(?:platform|erpnext|server|business|theme|tenant|crm|dining|website|print|engineering"
                        r"|real_estate|translation|setup|comms)) ?#(\d+))", re.I)


def _flux_refs(status: str) -> list[str]:
    m = FLUX_RE.search(status or "")
    return [x.strip() for x in m.group(1).split(",")] if m else []


def lane_finished(text: str, prs) -> tuple[bool | None, str]:
    """True when a lane's status note says it is done (a `State: done|finished|merged|complete` line), or every PR it
    names by repo (`zerone_x #12`, `zerone_x#12`, `platform #12`, the PR URL) is merged or closed; None when that
    cannot be read. A bare `#12` names no repo and is not counted."""
    if LANE_DONE_RE.search(text):
        return True, "its status note says it is done"
    refs = sorted({("zerone_" + (m.group(1) or m.group(3)).lower().replace("zerone_", ""), int(m.group(2) or m.group(4)))
                   for m in LANE_PR_RE.finditer(text)})
    if not refs:
        return False, "names no PR yet"
    open_, unread = [], []
    for repo, n in refs:
        try:
            d = prs.pr(repo, n)
        except Unreadable:
            unread.append("%s#%d" % (repo, n))
            continue
        if d.get("state") == "open":
            open_.append("%s#%d" % (repo, n))
    if open_:
        return False, "open: " + ", ".join(open_)
    if unread:
        return None, "cannot read " + ", ".join(unread)
    return True, "every PR it names is merged or closed (%s)" % ", ".join("%s#%d" % r for r in refs)


def check_registry(root: str, repo: str, registry: str = HOME_REGISTRY, base: str | None = None, body: str = "",
                   lanes_dir: str | None = None, require_api: bool = False, today: str | None = None,
                   prs=None, notices: list | None = None) -> list[str]:
    """The authored registry (zerone_erpnext standards/contracts.json and system-map.md's "in flux:" notes).
    (1) Staleness: an in-flux reference to a PR that is merged or closed, or to a lane whose status note says it is
    done, fails; so does a contract in flux past its flux_until (or one set more than FLUX_MAX_DAYS ahead). A PR of
    `repo` (the job's own repo) must be readable; another repo's PR that this token cannot read is a notice (bounded
    by flux_until) unless require_api (the server run, which can read every repo). Lanes are read only with
    lanes_dir (their notes live on the server). (2) With a base: a contract that was stable on the base and is in flux
    or gone now needs each consumer repo's acknowledgement, as a changed fixture does (docs/contracts.md)."""
    import datetime
    prs = prs if prs is not None else GitHubPRs(root=root, repo=repo)
    notices = notices if notices is not None else []
    doc = load_contracts(os.path.join(root, registry))
    day = datetime.date.fromisoformat(today) if today else datetime.datetime.now(datetime.timezone.utc).date()
    errs = []
    places = [("contract %s" % c["id"], c["status"], c["flux_until"]) for c in doc["contracts"] if c["status"] != "stable"]
    for c in doc["contracts"]:
        fx = c.get("fixture") or {}
        if c["status"] == "stable" and fx.get("pending"):
            until = datetime.date.fromisoformat(fx["pending_until"])
            if until < day:
                errs.append("contract %s: fixture %s pending past its pending_until %s: commit the fixture in %s (its "
                            "rollout) or move the date (at most %d days ahead)" % (c["id"], fx["path"], until,
                                                                                  c["producer"]["repo"], FLUX_MAX_DAYS))
            elif (until - day).days > FLUX_MAX_DAYS:
                errs.append("contract %s: fixture pending_until %s is more than %d days ahead" % (c["id"], until, FLUX_MAX_DAYS))
            else:
                notices.append("contract %s: fixture %s pending in %s until %s (%s): rule A does not hold it there yet"
                               % (c["id"], fx["path"], c["producer"]["repo"], until, fx["pending"]))
    smap = read_bytes(os.path.join(root, os.path.dirname(registry), "system-map.md"))
    for n, line in enumerate((smap or b"").decode("utf-8").splitlines(), 1):
        for m in FLUX_RE.finditer(line):
            u = NOTE_UNTIL_RE.match(line[m.end():])
            if u is None:
                errs.append("system-map.md:%d: an `%s` note needs its end date right after it (`%s until YYYY-MM-DD`, "
                            "at most %d days ahead), as a contract has flux_until" % (n, m.group(0), m.group(0), FLUX_MAX_DAYS))
            places.append(("system-map.md:%d" % n, m.group(0), u.group(1) if u else None))
    for where, status, until in places:
        if until is not None:
            try:
                until = datetime.date.fromisoformat(until)
            except ValueError:
                errs.append("%s: %s is not a date" % (where, until))
                until = day
            if until < day:
                errs.append("%s: in flux past its %s %s: make it stable with a fixture, or re-check the reference and "
                            "move the date (at most %d days ahead)" % (where, "flux_until" if where.startswith("contract")
                                                                       else "until", until, FLUX_MAX_DAYS))
            elif (until - day).days > FLUX_MAX_DAYS:
                errs.append("%s: %s %s is more than %d days ahead" % (where, "flux_until" if where.startswith("contract")
                                                                      else "until", until, FLUX_MAX_DAYS))
        for ref in _flux_refs(status):
            if ref.startswith("lane "):
                name = ref[5:]
                if not lanes_dir:
                    notices.append("%s: %s not checked here (lane notes are on the server: --lanes-dir)" % (where, ref))
                    continue
                note = read_bytes(os.path.join(lanes_dir, "lane-%s-status.md" % name))
                if note is None:
                    errs.append("%s: %s has no status note lane-%s-status.md in %s" % (where, ref, name, lanes_dir))
                    continue
                done, why = lane_finished(note.decode("utf-8", errors="replace"), prs)
                if done:
                    errs.append("%s: %s has finished (%s): the registry is stale" % (where, ref, why))
                elif done is None:
                    (errs if require_api else notices).append("%s: %s: %s" % (where, ref, why))
                continue
            prepo, num = ref.split("#")
            try:
                d = prs.pr(prepo, int(num))
            except Unreadable as e:
                msg = "%s: %s cannot be read here (%s)" % (where, ref, e)
                if prepo == repo or require_api:
                    errs.append(msg + ": a reference must name a PR that exists")
                else:
                    notices.append(msg + "; bounded by flux_until, checked in full on the server (--require-api)")
                continue
            if d.get("state") != "open":
                errs.append("%s: %s is %s: the registry is stale (make the contract stable with a fixture from main, "
                            "or name what is still changing it)" % (where, ref, "merged" if d.get("merged") else d.get("state")))
    if base:
        prev = _base_contracts(root, base, registry)
        now = {c["id"]: c for c in doc["contracts"]}
        log = git(root, "log", "--format=%B", "%s..HEAD" % base)
        for cid, c in prev.items():
            if c.get("status") != "stable":
                continue
            cur = now.get(cid)
            if cur is not None and cur["status"] == "stable":
                continue
            what = "was stable on the base and is %s now" % ("removed" if cur is None else "'%s'" % cur["status"])
            since = _entry_changed_at(root, base, registry, cid)
            errs += _acks(c, what, set(), body + "\n" + log, prs, also=(cur or {}).get("consumers"), since=since)
    return errs


def _entry_changed_at(root: str, base: str, registry: str, cid: str):
    """When the base last changed contract `cid` in the registry (the commit time), else the base commit's time."""
    def entry(ref):
        try:
            return _base_contracts(root, ref, registry).get(cid)
        except RuntimeError:
            return None
    for line in git(root, "log", "-n", "200", "--format=%H %cI", base, "--", registry).splitlines():
        sha, when = line.split(" ", 1)
        if entry(sha) != entry(sha + "^"):
            return _when(when)
    return _when(git(root, "log", "-1", "--format=%cI", base).strip())


# ---- rule B: registered surface (whitelisted methods, boot keys, cross-repo references), fed to the ratchet

SURFACE_SKIP_RE = re.compile(r"(^|/)(tests?|node_modules|dist|build|__pycache__)(/|$)|^\.zerone/|^standards/|^\.github/"
                             r"|(^|/)test_[^/]*$|_test\.py$|\.test\.[cm]?[jt]sx?$|\.spec\.[cm]?[jt]sx?$|\.min\.js$")
SURFACE_JS_EXT = (".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx", ".vue", ".html")
DOTTED_FULL_RE = re.compile(r"^(?:/api/method/)?(zerone_[a-z][a-z0-9_]*(?:\.[A-Za-z_]\w*)+)$")
DOTTED_IN_JS_RE = re.compile(r"""["'`](?:/api/method/)?(zerone_[a-z][a-z0-9_]*(?:\.[A-Za-z_]\w*)+)["'`]""")
BOOT_NAMES = ("bootinfo", "boot")


def _own_packages(root: str, repo: str) -> set:
    return {repo} | {d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "__init__.py"))}


def _module_of(path: str) -> str:
    mod = path[:-3].replace("/", ".")
    return mod[:-9] if mod.endswith(".__init__") else mod


DYNAMIC = "<dynamic>"
DYNAMIC_CALLS = ("import_module", "get_attr", "call", "enqueue", "get_hooks", "run_method")
TEST_SEG_RE = re.compile(r"^(?:tests?|test_\w*|\w*_tests?)$")


def _is_whitelist(dec, aliases=()) -> bool:
    """`@frappe.whitelist`, `@whitelist(...)`, or a name bound to one (`guest = frappe.whitelist(allow_guest=True)`)."""
    node = dec.func if isinstance(dec, ast.Call) else dec
    return (isinstance(node, ast.Name) and (node.id == "whitelist" or node.id in aliases)) \
        or (isinstance(node, ast.Attribute) and node.attr == "whitelist")


def _guest_call(node) -> bool:
    """`whitelist(allow_guest=<anything but a literal False>)`: open to guests (a value known only at run time counts)."""
    return isinstance(node, ast.Call) and any(k.arg == "allow_guest" and not (isinstance(k.value, ast.Constant)
                                                                           and not k.value.value) for k in node.keywords)


def _whitelist_aliases(tree, guest: set | None = None) -> set:
    """Names bound to a whitelist decorator; with `guest`, also collects the ones bound to allow_guest."""
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "frappe":
            out |= {a.asname for a in node.names if a.name == "whitelist" and a.asname}
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and _is_whitelist(node.value) and isinstance(node.value, (ast.Call, ast.Attribute, ast.Name)):
            out.add(node.targets[0].id)
            if guest is not None and _guest_call(node.value):
                guest.add(node.targets[0].id)
    return out


def _boot_keys(node, names=BOOT_NAMES):
    """Boot keys a statement sets: `<boot>.k =`, `<boot>["k"] =`, `<boot>.setdefault("k", ..)`, `<boot>.update({"k": ..})`
    and `update(k=..)`, `setattr(<boot>, "k", ..)`; a key computed at run time is `<dynamic>` (it cannot be
    registered: name it literally, or keep it baselined)."""
    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else []
    for t in targets:
        if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id in names:
            yield t.attr, node.lineno
        elif isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id in names:
            k = t.slice
            yield (k.value if isinstance(k, ast.Constant) and isinstance(k.value, str) else DYNAMIC), node.lineno
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        f, args, kws = node.value.func, node.value.args, node.value.keywords
        if isinstance(f, ast.Name) and f.id == "setattr" and len(args) >= 2 and isinstance(args[0], ast.Name) \
                and args[0].id in names:
            yield (args[1].value if isinstance(args[1], ast.Constant) and isinstance(args[1].value, str) else DYNAMIC), node.lineno
        elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in names:
            if f.attr == "setdefault" and args:
                yield (args[0].value if isinstance(args[0], ast.Constant) and isinstance(args[0].value, str) else DYNAMIC), node.lineno
            elif f.attr == "update":
                for a in args:
                    if isinstance(a, ast.Dict):
                        for k in a.keys:
                            yield (k.value if isinstance(k, ast.Constant) and isinstance(k.value, str) else DYNAMIC), node.lineno
                    else:
                        yield DYNAMIC, node.lineno
                for k in kws:
                    yield (k.arg if k.arg else DYNAMIC), node.lineno


def _dynamic_head(node):
    """The literal start of a name built at run time ("zerone_" + x, f"zerone_{app}.hooks"), or None."""
    while isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        node = node.left
    if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
        node = node.values[0]
    elif isinstance(node, ast.JoinedStr):
        return None
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _test_target(sym: str) -> bool:
    return any(TEST_SEG_RE.match(seg) for seg in sym.split(".")[1:])


def _py_surface(path: str, text: str, own: set):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return
    mod = _module_of(path)
    guests = set()
    aliases = _whitelist_aliases(tree, guests)
    named = set()  # call-form whitelists assigned to a name: reported once, under that name

    def wl_call(node):
        return isinstance(node, ast.Call) and isinstance(node.func, ast.Call) and _is_whitelist(node.func, aliases)

    def guest(dec):
        """allow_guest on the decorator itself, or a name bound to such a decorator (`@guest`)."""
        return _guest_call(dec) or (isinstance(dec, ast.Name) and dec.id in guests) \
            or (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Name) and dec.func.id in guests)

    def walk(node, prefix, boots):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, ast.ClassDef):
                yield from walk(ch, prefix + [ch.name], boots)
                continue
            inner = boots
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                wl = [d for d in ch.decorator_list if _is_whitelist(d, aliases)]
                if wl:
                    yield "guest" if any(guest(d) for d in wl) else "whitelist", ".".join([mod, *prefix, ch.name]), ch.lineno
                if "boot" in ch.name.lower() and ch.args.args:  # boot_session(bi): bi is the boot dict
                    inner = boots | {ch.args.args[0].arg}
            if isinstance(ch, ast.Assign) and wl_call(ch.value) and len(ch.targets) == 1 and isinstance(ch.targets[0], ast.Name):
                named.add(id(ch.value))
                yield "guest" if guest(ch.value.func) else "whitelist", ".".join([mod, *prefix, ch.targets[0].id]), ch.lineno
            elif wl_call(ch) and id(ch) not in named:  # frappe.whitelist()(fn) made at run time (a factory)
                arg = ch.args[0] if ch.args else None
                leaf = arg.id if isinstance(arg, ast.Name) and not prefix else None
                yield ("guest" if guest(ch.func) else "whitelist",
                       ("%s.%s" % (mod, leaf)) if leaf else "%s.%s()" % (mod, ".".join(prefix) or DYNAMIC), ch.lineno)
            for key, line in _boot_keys(ch, boots):
                yield "boot-key", "boot:" + key, line
            if isinstance(ch, ast.Import):
                for a in ch.names:
                    if a.name.startswith("zerone_") and a.name.split(".")[0] not in own:
                        yield "cross-repo", a.name, ch.lineno
            elif isinstance(ch, ast.ImportFrom) and not ch.level and (ch.module or "").startswith("zerone_") \
                    and ch.module.split(".")[0] not in own:
                for a in ch.names:
                    yield "cross-repo", ch.module + ("" if a.name == "*" else "." + a.name), ch.lineno
            elif isinstance(ch, ast.Constant) and isinstance(ch.value, str):
                m = DOTTED_FULL_RE.match(ch.value)
                if m and m.group(1).split(".")[0] not in own:
                    yield "cross-repo", m.group(1), ch.lineno
            elif isinstance(ch, ast.Call) and ch.args:
                f = ch.func
                fname = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
                head = _dynamic_head(ch.args[0]) if fname in DYNAMIC_CALLS and not isinstance(ch.args[0], ast.Constant) else None
                if head is not None and head.replace("/api/method/", "").startswith("zerone_"):
                    head = head.replace("/api/method/", "")
                    first = head.split(".")[0]
                    if not ("." in head and first in own):
                        yield "cross-repo", head + DYNAMIC, ch.lineno
            yield from walk(ch, prefix + [ch.name] if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)) else prefix, inner)
    yield from walk(tree, [], set(BOOT_NAMES))


def load_endpoints(root: str, own: set) -> list[str]:
    """The repo's own endpoints file (.zerone/endpoints.json, written in that repo, not generated): module globs whose
    whitelisted methods are this repo's own API (its frontend, hooks), so a new method in a listed module needs no
    registry change. `{"schema": "zerone.endpoints/v1", "endpoints": [{"match": "zerone_x.api.*", "reason": "..."}]}`."""
    raw = read_bytes(os.path.join(root, ENDPOINTS_REL))
    if raw is None:
        return []
    doc = json.loads(raw)
    if not isinstance(doc, dict) or doc.get("schema") != ENDPOINTS_SCHEMA or not isinstance(doc.get("endpoints"), list):
        raise ValueError("%s: schema must be %s with an endpoints list" % (ENDPOINTS_REL, ENDPOINTS_SCHEMA))
    out = []
    for i, e in enumerate(doc["endpoints"]):
        m = e.get("match") if isinstance(e, dict) else None
        why = ("endpoints are methods, not boot keys" if str(m).startswith("boot:") else symbol_problem(m)
               or (None if str(m).split(".")[0] in own else "not one of this repo's packages"))
        if why:
            raise ValueError("%s entry %d: match %r: %s" % (ENDPOINTS_REL, i, m, why))
        if not isinstance(e.get("reason"), str) or len(e["reason"].strip()) < ACK_REASON_MIN:
            raise ValueError("%s entry %d: reason (who calls it) needs %d or more characters" % (ENDPOINTS_REL, i, ACK_REASON_MIN))
        out.append(m)
    return out


def scan_surface(root: str, repo: str, registry: str) -> list[tuple[str, str, int, str]]:
    """Unregistered surface of this repo as (rule, path, line, caller>callee), the ratchet's generic findings: a
    whitelisted method or a boot key that no contract this repo produces lists among producer.symbols (exactly, as a
    module prefix or a glob) and that the repo's .zerone/endpoints.json does not list, and a reference to another
    zerone_* app (import, dotted string, /api/method/ call, a name built at run time) not covered by a contract listing
    this repo as a consumer. References to another app's tests are not contracts and are skipped. Static and literal:
    shell scripts and templates are not seen (review-only)."""
    doc = load_contracts(registry)
    produced, read_from = [], []
    for c in doc.get("contracts", []):
        syms = c["producer"].get("symbols") or []
        if c["producer"]["repo"] == repo:
            produced += syms
        if any(x["repo"] == repo for x in c["consumers"]):
            read_from += [s for s in syms if not s.startswith("boot:")]
    own = _own_packages(root, repo)
    endpoints = load_endpoints(root, own)
    out = []
    for path in git(root, "ls-files").splitlines():
        if SURFACE_SKIP_RE.search(path) or not path.endswith((".py",) + SURFACE_JS_EXT):
            continue
        raw = read_bytes(os.path.join(root, path))
        if raw is None:
            continue
        text = raw.decode("utf-8", errors="replace")
        caller = _module_of(path) if path.endswith(".py") else path
        if path.endswith(".py"):
            found = list(_py_surface(path, text, own))
        else:
            found = [("cross-repo", m.group(1), n) for n, line in enumerate(text.splitlines(), 1)
                     for m in DOTTED_IN_JS_RE.finditer(line) if m.group(1).split(".")[0] not in own]
        for kind, sym, line in found:
            exact = kind == "guest"   # open to guests: registered one by one, never by a module or a glob
            kind = "whitelist" if exact else kind
            if kind in ("whitelist", "boot-key") and any(symbol_covers(s, sym, exact) for s in produced):
                continue
            if kind == "whitelist" and any(symbol_covers(s, sym, exact) for s in endpoints):
                continue
            if kind == "cross-repo" and (_test_target(sym) or any(symbol_covers(s, sym) for s in read_from)):
                continue
            out.append(("%s:%s" % (kind, sym), path, line, "%s>%s" % (caller, sym)))
    return sorted(out)


# --------------------------------------------------------------------------- PR body

PR_SECTIONS = [
    ("## Summary", []),
    ("## What else this touches", ["Callers / consumers", "Contracts affected", "Cleanup done", "Retired layers touched"]),
    ("## Tests / sabotage shown", []),
]
AI_ATTR_RE = re.compile(r"co-authored-by:\s*claude|generated with \[?claude|noreply@anthropic\.com", re.I)


def _meaningful(text: str) -> bool:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for line in text.splitlines():
        s = line.strip().lstrip("-*").strip()
        if s and s not in ("...", "TODO", "TBD") and not re.fullmatch(r"\*\*[^*]+:?\*\*:?", s):
            return True
    return False


def check_pr_body(body: str) -> list[str]:
    errs = []
    if AI_ATTR_RE.search(body):
        errs.append("PR body contains AI attribution")
    heads = [(m.start(), m.group(0).strip()) for m in re.finditer(r"^## .+$", body, re.M)]
    for title, subs in PR_SECTIONS:
        idx = [i for i, (_, h) in enumerate(heads) if h.lower() == title.lower()]
        if not idx:
            errs.append("PR body: missing section '%s'" % title)
            continue
        start = heads[idx[0]][0] + len(title)
        end = heads[idx[0] + 1][0] if idx[0] + 1 < len(heads) else len(body)
        sec = body[start:end]
        if not _meaningful(sec):
            errs.append("PR body: section '%s' is empty" % title)
        for sub in subs:
            m = re.search(r"^\s*[-*]\s*\*\*%s:?\*\*:?(.*)$" % re.escape(sub), sec, re.M | re.I)
            if not m or not re.sub(r"<!--.*?-->", "", m.group(1)).strip():
                errs.append("PR body: '%s' under '%s' must be answered (write 'none' if none)" % (sub, title))
    return errs


# --------------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="zstd_check.py", description=__doc__.split("\n")[0])
    p.add_argument("--root", default=".")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("block")
    bl = sub.add_parser("baselines", help="baselines on the base still exist, are valid and did not grow")
    bl.add_argument("--base-ref", required=True)
    gu = sub.add_parser("generated-unchanged", help="generated artifacts unchanged vs base (skip on standards/sync)")
    gu.add_argument("--base-ref", required=True)
    cr = sub.add_parser("cross-repo", help="no workflow checks out another zero-one-erp repository (D-20261115-8)")
    cr.add_argument("--repo", required=True, help="this repository's name")
    for name in ("suppressions", "retired"):
        s = sub.add_parser(name)
        g = s.add_mutually_exclusive_group(required=True)
        g.add_argument("--base-ref")
        g.add_argument("--staged", action="store_true")
        s.add_argument("--exclude", action="append", default=[], help="path prefix to skip (repeatable), e.g. the checker's own sources")
        if name == "retired":
            s.add_argument("--registry", default=".zerone/standards/retired-layers.json")
            s.add_argument("--repo", default=None, help="only entries whose scan_repos include this repo")
    r = sub.add_parser("ratchet")
    r.add_argument("--tool", required=True, choices=["ruff", "shellcheck", "semgrep", "stylelint", "gitleaks", "vulture", "generic"])
    r.add_argument("--input", required=True, help="tool machine output file, or - for stdin")
    r.add_argument("--baseline", required=True, help="repo-relative baseline path, e.g. .zerone/baselines/ruff.json")
    r.add_argument("--base-ref", help="refuse a baseline that grew relative to this ref")
    r.add_argument("--write", action="store_true", help="create, or shrink-only update, the baseline")
    r.add_argument("--tool-version", default="unknown")
    b = sub.add_parser("pr-body")
    b.add_argument("--file", required=True)
    ct = sub.add_parser("contracts", help="rule A: fixtures of this repo's stable contracts current; changes acknowledged")
    ct.add_argument("--repo", required=True)
    ct.add_argument("--registry", default=".zerone/standards/contracts.json")
    ct.add_argument("--base-ref", help="PR base: a changed fixture must link each consumer repo's PR")
    ct.add_argument("--body-file", help="the PR description (CI writes it from the event payload)")
    ct.add_argument("--write-fixtures", action="store_true", help="write the extracted fixtures, then review the diff")
    rg = sub.add_parser("registry", help="the authored registry: no stale 'in flux'; a stable contract dropped is acknowledged")
    rg.add_argument("--repo", required=True, help="the job's own repo: its PRs must be readable")
    rg.add_argument("--registry", default=HOME_REGISTRY)
    rg.add_argument("--base-ref", help="PR base: a contract stable there and in flux or gone now needs consumer acks")
    rg.add_argument("--body-file")
    rg.add_argument("--lanes-dir", help="lane status notes (lane-<name>-status.md); server runs only")
    rg.add_argument("--require-api", action="store_true", help="every PR must be readable (server run with a token that reads all repos)")
    rg.add_argument("--today", help="YYYY-MM-DD instead of the UTC date (tests)")
    dg = sub.add_parser("digits", help="Western digits only (D-20261128-2): findings vs the shrink-only baseline")
    dg.add_argument("--policy", default=DIGITS_POLICY, help="the generated policy (never a repo's own list)")
    dg.add_argument("--baseline", default=DIGITS_BASELINE)
    dg.add_argument("--base-ref", help="PR base: refuse a baseline that grew; note a changed policy")
    dg.add_argument("--write", action="store_true", help="create, or shrink-only update, the baseline")
    dg.add_argument("--list", action="store_true", help="print every finding, baselined or not: rule<TAB>path<TAB>line")
    sf = sub.add_parser("surface", help="rule B: print unregistered surface as generic findings for `ratchet --tool generic`")
    sf.add_argument("--repo", required=True)
    sf.add_argument("--registry", default=".zerone/standards/contracts.json")
    a = p.parse_args(argv)
    root = os.path.abspath(a.root)
    try:
        if a.cmd == "block":
            errs = check_block(root)
        elif a.cmd == "baselines":
            errs = check_baselines(root, a.base_ref)
        elif a.cmd == "generated-unchanged":
            errs = check_generated_unchanged(root, a.base_ref)
        elif a.cmd == "suppressions":
            errs = check_suppressions(root, a.base_ref, a.staged, a.exclude)
        elif a.cmd == "retired":
            errs = check_retired(root, a.base_ref, a.staged, os.path.join(root, a.registry), a.repo, a.exclude)
            # The retired cross-repo checkouts (D-20261115-8) are checked here too, over the whole tree, so the
            # delivered standards workflow enforces the rule with no change to its steps.
            if a.repo:
                errs += check_cross_repo(root, a.repo)
        elif a.cmd == "cross-repo":
            errs = check_cross_repo(root, a.repo)
        elif a.cmd == "ratchet":
            a.root = root
            return cmd_ratchet(a)
        elif a.cmd == "pr-body":
            errs = check_pr_body(open(a.file, encoding="utf-8").read())
        elif a.cmd == "contracts":
            body = open(a.body_file, encoding="utf-8").read() if a.body_file else ""
            errs = check_contracts(root, a.repo, os.path.join(root, a.registry), a.base_ref, body, a.write_fixtures)
            if a.write_fixtures and not errs:
                print("contracts: fixtures written; review the diff and link each consumer repo's PR")
                return 0
        elif a.cmd == "digits":
            policy = a.policy if os.path.isabs(a.policy) else os.path.join(root, a.policy)
            if a.list:
                for rule, path, line in scan_digits(root, load_digits_policy(policy)):
                    print("%s\t%s\t%d" % (rule, asc(path), line))
                return 0
            return check_digits(root, policy, a.baseline, a.base_ref, a.write)
        elif a.cmd == "surface":
            for rule, path, line, pair in scan_surface(root, a.repo, os.path.join(root, a.registry)):
                print("%s\t%s\t%d\t%s" % (rule, path, line, pair))
            return 0
        elif a.cmd == "registry":
            body = open(a.body_file, encoding="utf-8").read() if a.body_file else ""
            notes = []
            errs = check_registry(root, a.repo, a.registry, a.base_ref, body, a.lanes_dir, a.require_api, a.today, notices=notes)
            for n in notes:
                print("NOTICE registry: " + asc(n))
        else:
            return 2
    except (RuntimeError, ValueError, KeyError, OSError, json.JSONDecodeError) as e:
        print("ERROR %s: %s" % (a.cmd, asc(str(e))))
        return 2
    for e in errs:
        print("FAIL %s: %s" % (a.cmd, asc(e)))
    print("%s: %s" % (a.cmd, "OK" if not errs else "%d violation(s)" % len(errs)))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
