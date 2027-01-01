"""Counts the meaningful lines in a change, from the patch that GitHub gives us.

A patch marks each line: "+" added, "-" removed, " " unchanged. We count added lines,
and a rewritten line counts once. We leave out blank lines, comments, Python
docstrings, and lines where only the whitespace changed or that only moved.
"""

import json
import re
from collections import Counter
from pathlib import PurePosixPath

QUOTES = ('"""', "'''")

# Comment styles: how a comment line starts, then the start and end of longer comments.
HASH = (r"#", [])
SLASH = (r"//", [("/*", "*/")])
DASH = (r"--", [("/*", "*/")])
WEB = (r"//", [("<!--", "-->"), ("/*", "*/")])

# The one list of files that count as code, each with its comment style.
CODE_FILES = {
    **dict.fromkeys([".py", ".pyw", ".pyi"], HASH),  # Python also has docstrings, see below
    **dict.fromkeys([".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"], (r"//", [("{/*", "*/}"), ("/*", "*/")])),
    **dict.fromkeys([".java", ".kt", ".kts", ".scala", ".sc", ".groovy"], SLASH),
    **dict.fromkeys([".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".ino", ".pde", ".mm"], SLASH),
    **dict.fromkeys([".cs", ".go", ".rs", ".swift", ".dart", ".sol"], SLASH),
    **dict.fromkeys([".v", ".vh", ".sv", ".svh"], SLASH),  # Verilog
    ".php": (r"//|#(?!\[)", [("<!--", "-->"), ("/*", "*/")]),  # #[...] is code in PHP
    ".rb": (r"#", [("=begin", "=end")]),
    ".pl": (r"#", [("=pod", "=cut"), ("=head1", "=cut")]),
    ".jl": (r"#", [("#=", "=#")]),
    **dict.fromkeys([".r", ".ex", ".exs", ".sh", ".bash", ".zsh"], HASH),
    ".ps1": (r"#", [("<#", "#>")]),
    ".lua": (r"--", [("--[[", "]]")]),
    ".hs": (r"--", [("{-", "-}")]),
    **dict.fromkeys([".sql", ".vhd", ".vhdl"], DASH),
    ".m": (r"%|//", [("%{", "%}"), ("/*", "*/")]),  # MATLAB, or Objective-C
    ".fs": (r"//", [("(*", "*)")]),
    **dict.fromkeys([".clj", ".cljs"], (r";", [])),
    ".erl": (r"%", []),
    **dict.fromkeys([".html", ".htm", ".vue", ".svelte"], WEB),
    ".css": (None, [("/*", "*/")]),
    **dict.fromkeys([".scss", ".sass", ".less"], SLASH),
}
UNKNOWN = (None, [])  # Only blank lines are left out

NOTEBOOK = ".ipynb"
NOTEBOOK_LANGUAGES = {"r": ".r", "julia": ".jl", "scala": ".scala"}  # Python if not listed


def count_meaningful_lines(patch, path):
    suffix = PurePosixPath(path.lower()).suffix
    added, removed = Counter(), Counter()
    for hunk in _split_hunks(patch):
        new_side = [line for line in hunk if line[0] in "+ "]
        is_code = _find_code([line[1:].strip() for line in new_side], suffix)
        hunk_added = [
            _squash(line) for line, code in zip(new_side, is_code) if line[0] == "+" and code
        ]
        hunk_removed = [_squash(line) for line in hunk if line[0] == "-"]
        # The same text split over different lines is also only a whitespace change.
        if "".join(hunk_added) == "".join(hunk_removed):
            continue
        added.update(hunk_added)
        removed.update(hunk_removed)
    return (added - removed).total()


def count_notebook_lines(text):
    """Count the code in a Jupyter notebook. Text cells, outputs and settings do not count."""
    notebook = json.loads(text)
    language = notebook.get("metadata", {}).get("language_info", {}).get("name", "")
    suffix = NOTEBOOK_LANGUAGES.get(str(language).lower(), ".py")
    total = 0
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            lines = "".join(cell["source"]).splitlines()  # "source" is a list or one string
            total += sum(_find_code([line.strip() for line in lines], suffix))
    return total


def _split_hunks(patch):
    """A patch has one or more hunks, and each starts with a line like @@ -1,4 +1,6 @@."""
    hunks = []
    for line in patch.split("\n"):
        if line.startswith("@@"):
            hunks.append([])
        elif hunks and line[:1] in ("+", "-", " "):
            hunks[-1].append(line)
    return hunks


def _squash(line):
    """Remove the +/- mark and all whitespace, so only real differences are left."""
    return "".join(line[1:].split())


# Telling code from comments


def _find_code(lines, suffix):
    """Return True for each line that is code, and False for blank lines and comments."""
    if suffix in (".py", ".pyw", ".pyi"):
        return _find_python(lines)
    return _find_other(lines, *CODE_FILES.get(suffix, UNKNOWN))


def _find_python(lines):
    # A hunk can start in the middle of a docstring. If reading it normally ends
    # inside an open string, try again as if we had started inside one.
    first_try = None
    for start in (None, *QUOTES):
        is_code, still_open = _read_python(lines, docstring=start)
        if not still_open:
            return is_code
        first_try = first_try or is_code
    return first_try


def _read_python(lines, docstring):
    is_code = []
    text = None  # Set inside a long string that is a value, which counts as code
    for line in lines:
        if docstring:
            is_code.append(False)
            if docstring in line:
                docstring = None
        elif text:
            is_code.append(bool(line))
            if text in line:
                text = None
        else:
            quote = next((q for q in QUOTES if line.count(q) % 2 == 1), None)
            starts_docstring = line.startswith(QUOTES)
            is_code.append(bool(line) and not line.startswith("#") and not starts_docstring)
            if quote and starts_docstring:
                docstring = quote
            elif quote:
                text = quote
    return is_code, bool(docstring or text)


def _find_other(lines, marker, blocks):
    """Every language except Python. marker starts a comment line, blocks are longer comments."""
    if ("/*", "*/") in blocks and all(re.match(r"\*(\s|/|$)", line) for line in lines if line):
        return [False] * len(lines)  # The middle of a long comment. "*count += 1;" is not one

    inside = _starts_inside(lines, marker, blocks)
    is_code, still_open = _read_other(lines, marker, blocks, inside, after_code=True)
    if still_open:
        # A "/*" after some code never ended, so it was probably part of the code.
        is_code, _ = _read_other(lines, marker, blocks, inside, after_code=False)
    return is_code


def _starts_inside(lines, marker, blocks):
    """If a comment ends before any has started, the hunk began inside it. Return its end."""
    for line in lines:
        if marker and re.match(marker, line):
            continue
        line = _without_strings(line)
        for start, end in blocks:
            if start in ("/*", "<!--"):
                ending = re.search(rf"(^|\s)\**{re.escape(end)}(?![\w*.])", line)
                if ending and start not in line[: ending.end()]:
                    return end
        if any(start in line for start, _ in blocks):
            return None
    return None


def _read_other(lines, marker, blocks, inside, after_code):
    """inside is the text that ends the current long comment, or None outside one."""
    is_code = []
    for line in lines:
        code = False
        while line:
            if inside:
                _, ended, line = line.partition(inside)
                line = line.strip()
                inside = None if ended else inside
                continue
            block = next((block for block in blocks if line.startswith(block[0])), None)
            if block:
                line, inside = line[len(block[0]) :], block[1]
            elif marker and re.match(marker, line):
                break
            else:
                code = True
                inside = _comment_after_code(line, marker, blocks) if after_code else None
                break
        is_code.append(code)
    return is_code, bool(inside)


def _comment_after_code(line, marker, blocks):
    """For "x = 1; /* note", return the "*/" that will end the comment."""
    line = _without_strings(line)
    if marker and "//" in marker:
        line = line.split("//")[0]
    for start, end in blocks:
        if start in ("/*", "<!--") and start in line and end not in line[line.rfind(start) :]:
            return end
    return None


def _without_strings(line):
    return re.sub(r'"(\\.|[^"\\])*"|\'(\\.|[^\'\\])*\'|`[^`]*`', "", line)
