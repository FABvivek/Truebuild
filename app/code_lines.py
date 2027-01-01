"""Counts the meaningful lines in a change, from the patch that GitHub gives us.

A patch marks each line: "+" added, "-" removed, " " unchanged. We count added lines,
and a rewritten line counts once. We leave out blank lines, comments, Python
docstrings, and lines where only the whitespace changed or that only moved.
"""

from collections import Counter

QUOTES = ('"""', "'''")


def count_meaningful_lines(patch, language):
    added, removed = Counter(), Counter()
    for hunk in _split_hunks(patch):
        new_side = [line for line in hunk if line[0] in "+ "]
        is_code = _find_code([line[1:].strip() for line in new_side], language)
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


def _find_code(lines, language):
    """Return True for each line that is code, and False for blank lines and comments."""
    if language == "JavaScript":
        return _find_javascript(lines)
    # A hunk can start in the middle of a docstring. If reading it normally ends
    # inside an open string, try again as if we had started inside one.
    first_try = None
    for start in (None, *QUOTES):
        is_code, still_open = _find_python(lines, docstring=start)
        if not still_open:
            return is_code
        first_try = first_try or is_code
    return first_try


def _find_python(lines, docstring):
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


def _find_javascript(lines):
    is_code = []
    in_comment = False
    for line in lines:
        if in_comment or line.startswith(("/*", "{/*", "*")):
            is_code.append(False)
            in_comment = "*/" not in line and (in_comment or not line.startswith("*"))
        else:
            is_code.append(bool(line) and not line.startswith("//"))
    return is_code
