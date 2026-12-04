#!/usr/bin/env python3
"""Count physical and nonblank, non-comment source lines in an explicit ThreadX file list."""
import argparse
import hashlib
import json
from pathlib import Path
import re


SUFFIXES = {".c", ".h", ".S", ".s", ".ld"}
QUOTED = r'"(?:\\[\s\S]|[^"\\\n])*"' r"|'(?:\\[\s\S]|[^'\\\n])*'"
BLOCK = r"/(?:\\\n)*\*[\s\S]*?(?:\*(?:\\\n)*/|\Z)"
TAIL = r"(?:\\\n|[^\n])*"
CPP = (r"(?:if|ifdef|ifndef|else|elif|elifdef|elifndef|endif|define|undef|"
       r"include|include_next|pragma|error|warning|line|ident|import|embed)\b")


def count(raw, suffix, *, cpp_profile=False):
    """Count source lines, not expanded CPP output. Default preserves the original scope audit."""
    if suffix not in SUFFIXES or b"\0" in raw:
        raise ValueError(f"not a supported text source ({suffix}); expected .c/.h/.S/.s/.ld")
    text = raw.decode("utf-8-sig", errors="surrogateescape").replace("\r\n", "\n").replace("\r", "\n")
    physical = text.count("\n") + int(bool(text) and not text.endswith("\n"))
    comments = [BLOCK]
    if suffix != ".ld" or cpp_profile:
        comments.append(r"/(?:\\\n)*/" + TAIL)            # C/C++-style line comment
    if suffix in {".s", ".S"}:
        comments.append(r"@" + TAIL)                      # ARM GAS, not '#' immediates
    if suffix in {".s", ".S"} or (suffix == ".ld" and cpp_profile):
        prefix = r"^[ \t]*#"
        if suffix == ".S" or cpp_profile:                 # keep real CPP directives/line markers
            prefix += r"(?![ \t]*(?:" + CPP + r'|\d+[ \t]+"))'
        comments.append(prefix + TAIL)
    if suffix == ".ld" and not cpp_profile:               # historical, unpreprocessed linker script
        comments.append(r"#[^\n]*")
    tokens = re.compile(r"(?P<literal>" + QUOTED + r")|(?:" + "|".join(comments) + ")", re.MULTILINE)

    def mask(match):
        if match.lastgroup == "literal":
            return match[0]                               # e.g. "http://x" is not a comment
        return "\n" * match[0].count("\n") + " "

    clean = tokens.sub(mask, text)
    return physical, sum(bool(line.strip()) for line in clean.split("\n"))


def report(root, files, *, cpp_profile=False):
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"not a source root: {root}")
    records, seen = [], set()
    for name in files:
        path = (root / name).resolve(strict=True)
        relative = path.relative_to(root)                 # refuse paths outside the baseline
        if relative in seen:
            continue
        seen.add(relative)
        raw = path.read_bytes()
        try:
            physical, code = count(raw, path.suffix, cpp_profile=cpp_profile)
        except ValueError as exc:
            raise ValueError(f"{relative}: {exc}") from exc
        records.append(dict(path=relative.as_posix(), physical=physical, code=code,
                            sha256=hashlib.sha256(raw).hexdigest()))
    return dict(files=records, totals=dict(files=len(records),
                physical=sum(row["physical"] for row in records), code=sum(row["code"] for row in records)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="one ThreadX source root")
    parser.add_argument("--profile-cpp", action="store_true",
                        help="the learning profile preprocesses .s and .ld too; count their CPP directives")
    parser.add_argument("files", nargs="+", help="explicit source paths under that root; no recursion")
    args = parser.parse_args()
    try:
        result = report(args.root, args.files, cpp_profile=args.profile_cpp)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"count_loc: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
