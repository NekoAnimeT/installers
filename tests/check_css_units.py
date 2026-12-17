#!/usr/bin/env python3
"""Regression check: no CSS length property may carry a non-zero unitless value.

Root cause of the v1.3.0 "huge magnifier icon" bug: whole-number rem values
lost their unit when the local stylesheet was generated, e.g.
``.w-4{width:1.0}`` instead of ``.w-4{width:1rem}``.  Browsers drop invalid
declarations, so icons rendered at natural size and spacing collapsed.

Usage:
    python3 tests/check_css_units.py [path/to/style.css]   # audit (default)
    python3 tests/check_css_units.py --fix [path]          # audit + fix

Exit code 0 = clean, 1 = invalid declarations found.
"""
import re
import sys
from pathlib import Path

# Properties whose values are lengths (a bare non-zero number is invalid).
LENGTH_PROPS = {
    "width", "height", "min-width", "min-height", "max-width", "max-height",
    "padding", "padding-top", "padding-right", "padding-bottom", "padding-left",
    "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
    "gap", "row-gap", "column-gap",
    "top", "right", "bottom", "left", "inset",
    "font-size", "border-width", "border-top-width", "border-right-width",
    "border-bottom-width", "border-left-width", "border-radius",
    "outline-width", "outline-offset", "letter-spacing", "text-indent",
    "flex-basis",
}
# Properties that legitimately take unitless numbers — never flagged/fixed.
UNITLESS_OK = {
    "line-height", "opacity", "font-weight", "z-index", "flex", "flex-grow",
    "flex-shrink", "flex-order", "order", "column-count", "orphans",
    "widows", "zoom", "scale", "aspect-ratio",
}

DECL_RE = re.compile(r"([a-zA-Z-]+)\s*:\s*([^;{}]+)")
NUMBER_RE = re.compile(r"(?<![\w#.\-])(-?\d+(?:\.\d+)?)(?![\w%.\-])")


def find_problems(css: str):
    """Return list of (line_no, prop, value, token) for invalid declarations."""
    problems = []
    # Blank out comments and strings so their contents are never audited.
    scrubbed = re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group(0)), css, flags=re.S)
    scrubbed = re.sub(r"'[^']*'|\"[^\"]*\"", lambda m: " " * len(m.group(0)), scrubbed)
    for m in DECL_RE.finditer(scrubbed):
        prop = m.group(1).lower()
        if prop in UNITLESS_OK or prop not in LENGTH_PROPS:
            continue
        value = m.group(2).strip()
        if "var(" in value or "calc(" in value:
            continue
        for tok in NUMBER_RE.finditer(value):
            if float(tok.group(1)) != 0.0:
                line = scrubbed.count("\n", 0, m.start()) + 1
                problems.append((line, prop, value, tok.group(1)))
    return problems


def fix(css: str) -> tuple[str, int]:
    """Append 'rem' to non-zero unitless length tokens. Returns (css, count)."""
    count = 0

    def repl_decl(m: re.Match) -> str:
        nonlocal count
        prop = m.group(1).lower()
        if prop in UNITLESS_OK or prop not in LENGTH_PROPS:
            return m.group(0)
        value = m.group(2)
        if "var(" in value or "calc(" in value:
            return m.group(0)

        def repl_tok(t: re.Match) -> str:
            nonlocal count
            num = t.group(1)
            if float(num) == 0.0:
                return num
            count += 1
            # 1.0 -> 1rem, 2.0 -> 2rem (whole numbers lose the .0)
            if num.endswith(".0"):
                num = num[:-2]
            return num + "rem"

        return m.group(1) + ":" + NUMBER_RE.sub(repl_tok, value)

    # Only rewrite outside comments/strings: process segment by segment.
    parts = re.split(r"(/\*.*?\*/|'[^']*'|\"[^\"]*\")", css, flags=re.S)
    for i, part in enumerate(parts):
        if part.startswith("/*") or part[:1] in ("'", '"'):
            continue
        parts[i] = DECL_RE.sub(repl_decl, part)
    return "".join(parts), count


def main(argv: list[str]) -> int:
    fix_mode = "--fix" in argv
    args = [a for a in argv if a != "--fix"]
    path = Path(args[0]) if args else Path(__file__).resolve().parent.parent / "static" / "style.css"
    css = path.read_text(encoding="utf-8")

    if fix_mode:
        css, n = fix(css)
        if n:
            path.write_text(css, encoding="utf-8")
        print(f"fixed {n} unitless length value(s) in {path}")

    problems = find_problems(css)
    if problems:
        print(f"FAIL: {len(problems)} invalid unitless length declaration(s) in {path}:")
        for line, prop, value, tok in problems:
            print(f"  line {line}: {prop}: {value}  (bare number {tok!r} needs a unit)")
        return 1
    print(f"OK: no unitless length declarations in {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
