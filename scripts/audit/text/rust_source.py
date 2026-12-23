"""Reading Rust source without compiling it.

Masking comment and string-literal bodies so that a pattern matches
code rather than prose about code, and the primitives that takes: line
and nested block comments, raw and byte strings with any number of
hashes, and a char literal told apart from a lifetime.

None of it is a parse. The audit runs against checkouts of
repositories it does not build, so there is no compiler to ask, and
the questions it puts to Rust -- which attributes a file carries,
which string literals name a metric -- are answered by one
left-to-right walk.

That walk holds no backtracking construct, and is meant to keep none.
It reads arbitrary Rust from every repository in the fleet inside a
job capped at thirty minutes, where a quadratic scan over a
pathological file does not fail that one repository: it holds the
whole matrix leg open until the cap kills it.
"""

import re


#: A character literal, as opposed to a lifetime, which also starts with
#: a quote. Needed so that `'"'` is not read as opening a string.
#:
#: The escape branch consumes the escaped character before it looks for
#: the closing quote, so that `'\''` matches. A branch reading "a
#: backslash and then anything but a quote" took the escaped quote for
#: the closing one, which left the literal's real closing quote to open
#: a string running to the next quote in the file.
CHAR_LITERAL_RE = re.compile(r"'(?:\\.[^']*|[^\\'])'")

#: An opening raw string, `r"`, `r#"`, `br##"` and so on.
RAW_STRING_RE = re.compile(r'b?r(#*)"')


def is_raw_string_start(text, pos):
    """Does a raw string literal open at pos, rather than an identifier?"""
    if not RAW_STRING_RE.match(text, pos):
        return False
    return pos == 0 or not (text[pos - 1].isalnum() or text[pos - 1] == '_')


def skip_raw_string(text, pos):
    """The offset after the raw string opening at pos, and its body."""
    opening = RAW_STRING_RE.match(text, pos)
    closer = '"' + opening.group(1)
    close = text.find(closer, opening.end())
    if close == -1:
        return len(text), text[opening.end():]
    return close + len(closer), text[opening.end():close]


def skip_block_comment(text, pos):
    """The offset after the (nestable) block comment starting at pos."""
    depth = 0
    while pos < len(text):
        if text.startswith('/*', pos):
            depth += 1
            pos += 2
        elif text.startswith('*/', pos):
            depth -= 1
            pos += 2
            if depth == 0:
                return pos
        else:
            pos += 1
    return pos


def skip_string(text, pos):
    """The offset after the string literal whose opening quote is at pos."""
    pos += 1
    while pos < len(text):
        if text[pos] == '\\':
            pos += 2
        elif text[pos] == '"':
            return pos + 1
        else:
            pos += 1
    return len(text)


def mask_source(content, comments=True, strings=True):
    """Blank out comment and/or string-literal bodies, keeping offsets.

    Every search over Rust in the audit is a grep over source text,
    which counts a name written in a doc comment as a name the code
    registers and a commented-out call as a call. Blanking the bodies
    is what makes the grep answer the question it was asked.

    Bodies are replaced space for space, newlines are kept and the
    delimiters stay where they are, so every offset and line number in
    the result still addresses the same character of the original. A
    finding can therefore cite the line its match sits on, and a caller
    can read one view for structure and the other for the text it
    masked.

    Both constructs are recognised whichever of them is being blanked,
    because each one opens inside the other: `"http://x"` contains no
    comment, a comment mentioning the `"name"` field contains no
    string, and a scan blanking only what it was asked for read the
    rest of either file as one unterminated construct.

    A char literal is code and is kept. It can carry no name worth
    reading, and masking it would lose `'"'`, which is the case that
    makes a naive masker take everything after it for a string.
    """
    out = list(content)

    def blank(start, stop, closer=''):
        # The closer is kept only where the construct really closed.
        # An unterminated one runs to the end of the file and has
        # none, and taking the last characters of the file for it
        # would leave two characters of a comment unmasked.
        if closer and stop - len(closer) >= start and content.startswith(closer, stop - len(closer)):
            stop -= len(closer)
        for index in range(start, stop):
            if content[index] != '\n':
                out[index] = ' '

    pos, end = 0, len(content)
    while pos < end:
        char = content[pos]
        if content.startswith('//', pos):
            # `///` and `//!` are doc comments and `//!` can only be
            # the first thing in a file, but neither distinction
            # matters here: all three run to the newline, which is
            # never blanked.
            newline = content.find('\n', pos)
            stop = end if newline == -1 else newline
            if comments:
                blank(pos + 2, stop)
            pos = stop
        elif content.startswith('/*', pos):
            stop = skip_block_comment(content, pos)
            if comments:
                blank(pos + 2, stop, '*/')
            pos = stop
        elif is_raw_string_start(content, pos):
            # The body is taken from skip_raw_string() rather than
            # measured back from the closer, whose length varies with
            # the hash count and which an unterminated opener has not
            # got at all.
            body = RAW_STRING_RE.match(content, pos).end()
            pos, text = skip_raw_string(content, pos)
            if strings:
                blank(body, body + len(text))
        elif char == '"':
            stop = skip_string(content, pos)
            if strings:
                blank(pos + 1, stop, '"')
            pos = stop
        elif char == "'":
            literal = CHAR_LITERAL_RE.match(content, pos)
            pos = literal.end() if literal else pos + 1
        else:
            pos += 1
    return ''.join(out)


def mask_comments_and_strings(content):
    """The view structure is matched against: code only."""
    return mask_source(content)


def mask_strings(content):
    """The view an audit-ok marker is read from: code and comments.

    A marker is a comment, so the text that exempts a line has to be
    what survives masking. Searching the file itself for one instead
    lets a string constant quoting a marker exempt the code around it,
    which is the false pass the Python side of this already closed.
    """
    return mask_source(content, comments=False)


def mask_comments(content):
    """The view a name literal is read from: code and strings.

    A metric name is a string literal handed to a constructor, so the
    strings are the evidence and the comments are not. A doc comment
    above the constructor spells out the name it describes, and a
    comment block listing the names a component used to export spells
    out several; counting those files a finding against a name nothing
    registers.

    The mirror of mask_strings(). Taking one view for the other is how
    a check comes to report a name that is only discussed while
    missing the marker that exempts a name that is really there.
    """
    return mask_source(content, strings=False)
