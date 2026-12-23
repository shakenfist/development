"""The criterion about where a test lives.

A reader of a test suite should be able to tell a test of what an
operator runs from a test of the machinery the repository is developed
with. What decides which a test is, is what it guards, and that is a
judgment; this measures the part of it a parse can see, and the
`test-tooling-separation` shared block puts the rest to the reviewer.
"""

import ast
import re
import warnings

from audit.check import Check
from audit.files import require_tracked_paths
from audit.text.python_source import mask_strings


#: The directory, somewhere beneath a package's tests, that holds the
#: tests of the repository's own tooling.
TOOLING_DIRECTORY = 'tools'

#: Repository-root directories a tooling test reaches into. Not
#: TOOLING_DIRECTORY, which is beneath a package's tests.
TOOLING_ROOTS = ('tools', '.github')

#: A functional suite, which is run by CI against a deployment and is
#: not itself what is deployed: `shakenfist/deploy/shakenfist_ci/`,
#: `deploy/occystrap_ci/`.
CI_SUITE_RE = re.compile(r'(?:^|/)deploy/(\w+_ci)/')

#: The exemption, read from comments only so that a string quoting it
#: exempts nothing. The reason is part of the marker: an unexplained
#: exemption is indistinguishable from silencing a real finding.
MARKER_RE = re.compile(
    r'#[ \t]*audit-ok:[ \t]*test-tooling-separation\b'
    r'(?:[ \t]*--[ \t]*(\S.*))?')

#: How many files to name before summarising.
MAX_SHOWN = 5


def imported_names(tree, module):
    """Every dotted name an `import` in the tree binds, made absolute.

    `from a import b` yields `a.b`, which is right whether b is a
    module or something a defines: only a prefix is ever compared.
    `module` is the importing file's own dotted name, which a relative
    import is resolved against.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                parents = module.split('.')[:-node.level]
                base = '.'.join(parents + ([base] if base else []))
            for alias in node.names:
                yield f'{base}.{alias.name}'


def code_strings(tree):
    """Every string constant in the tree which is not a docstring.

    Prose naming a tool is how a product test explains itself; a string
    the code uses is how a test reaches the tool.
    """
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr):
                docstrings.add(id(first.value))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in docstrings):
            yield node.value


def names_tooling(tree, ci_suites):
    """Does the code hold a path into the repository's own tooling?

    `TOOLING_ROOTS` count only as the first component, because
    either may be an ordinary word further into a path. A functional
    suite's name is distinctive and counts anywhere.
    """
    for value in code_strings(tree):
        parts = value.removeprefix('./').split('/')
        if parts[0] in TOOLING_ROOTS or ci_suites.intersection(parts):
            return True
    return False


class PackageTest:
    """A tracked test module beneath a package's `tests` directory."""

    def __init__(self, path, tracked):
        self.path = path
        parts = path.split('/')
        self.tests_at = parts.index('tests')

        # The outermost package, since that is the name product code is
        # imported by however deep the tests sit within it.
        root = self.tests_at
        while root and '/'.join(parts[:root] + ['__init__.py']) in tracked:
            root -= 1
        self.root = root
        self.packaged = root < self.tests_at
        self.package = parts[root] if self.packaged else None
        self.module = '.'.join(parts[root:]).removesuffix('.py')
        self.is_tooling = TOOLING_DIRECTORY in parts[self.tests_at + 1:-1]

    def imports_product(self, names):
        return any(
            name.split('.')[0] == self.package
            and 'tests' not in name.split('.')
            for name in names)

    def imports_tooling(self, names, tooling_packages):
        return any(
            name == package or name.startswith(f'{package}.')
            for name in names for package in tooling_packages)


def package_tests(tracked):
    """The test modules a package carries, from the tracked paths."""
    tracked = set(tracked)
    for path in sorted(tracked):
        parts = path.split('/')
        if (re.fullmatch(r'test_\w+\.py', parts[-1])
                and 'tests' in parts[:-1]):
            test = PackageTest(path, tracked)
            if test.packaged:
                yield test


def tooling_packages(tests):
    """The dotted names of the directories holding tooling tests."""
    packages = set()
    for test in tests:
        if test.is_tooling:
            parts = test.module.split('.')
            start = parts.index('tests') + 1
            end = parts.index(TOOLING_DIRECTORY, start)
            packages.add('.'.join(parts[:end + 1]))
    return packages


def listed(paths):
    shown = ', '.join(paths[:MAX_SHOWN])
    extra = len(paths) - MAX_SHOWN
    return f'{shown} and {extra} more' if extra > 0 else shown


class ToolingSeparation(Check):
    id = 'test-tooling-separation'
    spec = 'docs/audits/test-tooling-separation.md'
    issue_title = 'Tooling tests kept apart from product tests'

    def applies(self, repo):
        if repo.props['is_docs_only']:
            return 'Documentation-only repository'
        if repo.props['not_python']:
            return 'Not a Python project'
        if not repo.props['has_pyproject_toml']:
            return 'No pyproject.toml (not a Python project)'
        return None

    def run(self, repo):
        """Check the clear cases, in both directions.

        A test outside the tooling directory is misplaced if its code
        names a path into the repository's tooling and imports nothing
        of the product. Both halves are needed: a product test may read
        a tool to hold the two in step, and a test importing no product
        code may be reading a shipped template. What that leaves
        unreported, chiefly a tooling test which also imports product
        code, is the reviewer's.

        A test outside the directory importing from inside it is
        reported however it is otherwise classed, because it makes the
        product suite depend on the tooling one.
        """
        tracked = require_tracked_paths(repo.path, '*.py')
        tests = list(package_tests(tracked))
        if not tests:
            return self.skip('No test modules inside a Python package')

        packages = tooling_packages(tests)
        # Only suites holding tracked Python are seen, which is every
        # suite the fleet has; `tracked` is narrowed to `*.py`.
        ci_suites = {match.group(1) for path in tracked
                     for match in CI_SUITE_RE.finditer(path)}

        misplaced, dependent, unexplained, unread = [], [], [], []
        for test in tests:
            if test.is_tooling:
                continue
            content = repo.read(test.path)
            if content is None:
                unread.append(test.path)
                continue
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    tree = ast.parse(content)
            except (SyntaxError, ValueError, RecursionError):
                unread.append(test.path)
                continue

            names = list(imported_names(tree, test.module))
            if test.imports_tooling(names, packages):
                dependent.append(test.path)

            marker = MARKER_RE.search(mask_strings(content))
            if marker:
                if not marker.group(1):
                    unexplained.append(test.path)
            elif (names_tooling(tree, ci_suites)
                    and not test.imports_product(names)):
                misplaced.append(test.path)

        problems = []
        if misplaced:
            problems.append(
                f'{len(misplaced)} test module(s) exercise this '
                f'repository\'s own tooling but are not in a '
                f'{TOOLING_DIRECTORY}/ directory beneath tests/: '
                f'{listed(misplaced)}')
        if dependent:
            problems.append(
                f'{len(dependent)} test module(s) import from the tooling '
                f'tests they should be separate from: {listed(dependent)}')
        if unexplained:
            problems.append(
                f'{len(unexplained)} test module(s) carry the audit-ok '
                f'marker with no reason after it: {listed(unexplained)}')

        note = (f' ({len(unread)} could not be read or parsed: '
                f'{listed(unread)})' if unread else '')
        if problems:
            return self.fail('; '.join(problems) + note)
        return self.ok(
            f'No tooling test found among the product tests, of '
            f'{len(tests)} test module(s){note}')
