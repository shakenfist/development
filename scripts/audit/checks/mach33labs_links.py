"""The criteria that send a reader from a repository to mach33labs.com.

mach33labs.com offers commercial support for Shaken Fist projects, and a
person who finds a repository, its package or its crate can only get
there if the repository says so. Two places carry that link: the GitHub
repository's Website field, and the package manifest. Both are checked
against the same rule, which is why they share this module.

A project with its own site is allowed to point at it, because that
site links to mach33labs.com itself. mach33labs.com has one "sheet" per
flagship project at /projects/<repository name>/, and a repository that
has one must point at its sheet rather than the home page. Which sheets
exist is read from the site's sitemap, once per run and only when the
verdict depends on it. A repository that is part of another project
links that project's sheet instead, and REPO_OVERRIDES says which:
see covering_sheet().
"""

import fnmatch
import json
import os
import tomllib
import urllib.parse
import xml.etree.ElementTree as ET

from audit.check import Check, ToolFailure
from audit.files import require_tracked_paths, rust_root_manifest


MACH33LABS_ORIGIN = 'https://mach33labs.com'
SITEMAP_URL = f'{MACH33LABS_ORIGIN}/sitemap.xml'

# An origin belongs here only while every page on it carries a link to
# mach33labs.com: pointing a repository at a site that does not would
# send its readers somewhere that cannot tell them where support is.
# shakenfist.com has the line in its footer.
LINKING_PROJECT_SITES = frozenset({'https://shakenfist.com'})

PROJECTS_PREFIX = '/projects/'

# A manifest that is only tool configuration, which publishes nothing.
NOT_PACKAGING = object()

# Crates named in one finding before the rest are counted.
MAX_LISTED = 5


def origin_of(url):
    """The lowercase scheme://host[:port] of a URL, or None if it has none."""
    if not isinstance(url, str):
        return None
    try:
        parts = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return None
    if not parts.scheme or not parts.netloc:
        return None
    return f'{parts.scheme}://{parts.netloc}'.lower()


def sheet_name(url):
    """The project a mach33labs.com sheet URL is for, or None if it is not one."""
    if origin_of(url) != MACH33LABS_ORIGIN:
        return None
    segments = urllib.parse.urlsplit(url.strip()).path.split('/')
    if len(segments) < 3 or '/'.join(segments[:2]) + '/' != PROJECTS_PREFIX:
        return None
    if segments[2] == '' or any(segments[3:]):
        return None
    return segments[2].lower()


def sheet_url(repo_name):
    return f'{MACH33LABS_ORIGIN}{PROJECTS_PREFIX}{repo_name.lower()}/'


def covering_sheet(repo):
    """The project whose sheet covers this repository: its own name, or the one REPO_OVERRIDES names.

    A repository that is part of another project -- a client library
    for a server, documented and supported with it -- has no sheet of
    its own and is not going to get one, so the project's sheet is
    where its readers belong. Without the override that link is another
    project's page, which this module rejects on sight.
    """
    return repo.props.get('mach33labs_sheet') or repo.name


def sheet_subject(repo):
    """How a finding names what the sheet it asks for is for."""
    covered = covering_sheet(repo)
    if covered.lower() == repo.name.lower():
        return repo.name
    return f'{repo.name}, which {covered} covers'


def sheets_in_sitemap(text):
    """The project names with a sheet, from a sitemaps.org <urlset> document.

    Raises ToolFailure for anything else: a page that is not a sitemap
    is the site being wrong, not the repository.
    """
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ToolFailure(f'{SITEMAP_URL} carries a DOCTYPE or entity declaration, which the audit will not parse',
                          transient=True)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ToolFailure(f'{SITEMAP_URL} is not well-formed XML: {e}', transient=True) from e
    kind = root.tag.rpartition('}')[2]
    if kind == 'sitemapindex':
        # Permanent until the audit reads the children, so not transient: that would be excused for ever.
        raise ToolFailure(f'{SITEMAP_URL} is a sitemap index, which the audit does not follow')
    if kind != 'urlset':
        raise ToolFailure(f'{SITEMAP_URL} is not a sitemaps.org urlset', transient=True)
    names = set()
    for element in root.iter():
        if element.tag.rpartition('}')[2] == 'loc' and element.text:
            name = sheet_name(element.text)
            if name:
                names.add(name)
    return names


def mach33labs_sheets(repo):
    """The set of project names mach33labs.com has a sheet for, fetched once."""
    if 'mach33labs-sheets' not in repo.memo:
        repo.memo['mach33labs-sheets'] = sheets_in_sitemap(repo.web.answer(SITEMAP_URL, 'the mach33labs.com sitemap'))
    return repo.memo['mach33labs-sheets']


def link_finding(repo, url, what):
    """None if `url` is an acceptable way for `what` to link to mach33labs, else why not.

    The one rule behind both criteria. The sitemap is fetched only
    when the verdict turns on it: a URL that is already the sheet, or
    on a linking project site, or nowhere near mach33labs.com, needs no
    answer from the site.
    """
    expected = sheet_url(covering_sheet(repo))
    if not isinstance(url, str) or not url.strip():
        return (f'{what} is not set: set it to {expected} (or the home page {MACH33LABS_ORIGIN}/ if mach33labs.com '
                'has no sheet for this project, or the project\'s own site where that site links to mach33labs.com)')
    origin = origin_of(url)
    if origin in LINKING_PROJECT_SITES:
        return None
    if origin != MACH33LABS_ORIGIN:
        return (f'{what} is {url}, which is neither on {MACH33LABS_ORIGIN}/ nor on a project site that links to it '
                f'({", ".join(sorted(LINKING_PROJECT_SITES))}); use {expected}')
    named = sheet_name(url)
    covered = covering_sheet(repo)
    if named == covered.lower():
        return None
    if named:
        return f'{what} is {url}, the sheet for {named}, not for {sheet_subject(repo)}: use {expected}'
    if covered.lower() in mach33labs_sheets(repo):
        return f'{what} is {url}, but mach33labs.com has a sheet for {covered}: use {expected}'
    return None


def inherited_field(data, field):
    """The workspace's [workspace.package] value for a field, or None."""
    workspace = data.get('workspace')
    package = workspace.get('package') if isinstance(workspace, dict) else None
    return package.get(field) if isinstance(package, dict) else None


def package_field(package, workspace_data, field):
    """A [package] field, following `field.workspace = true` into its workspace."""
    value = package.get(field)
    if isinstance(value, dict) and value.get('workspace') is True:
        return inherited_field(workspace_data, field)
    return value


def is_unpublished(package, workspace_data):
    """Does the package say `publish = false` (or an empty registry list)?"""
    publish = package_field(package, workspace_data, 'publish')
    return publish is False or publish == []


def member_directories(repo, root_dir, patterns, excluded):
    """The workspace's member directories, relative to the repository, in order.

    A pattern without a glob character names one directory. One with
    them is matched segment by segment against the directories that
    hold a tracked Cargo.toml, so `crates/*` does not reach into
    `crates/a/b`.
    """
    candidates = None
    found = []
    for pattern in patterns:
        if not isinstance(pattern, str):
            continue
        if not any(c in pattern for c in '*?['):
            matches = [os.path.normpath(os.path.join(root_dir, pattern))]
        else:
            if candidates is None:
                candidates = [os.path.dirname(path) for path in require_tracked_paths(repo.path, '*Cargo.toml')
                              if os.path.basename(path) == 'Cargo.toml']
            segments = pattern.split('/')
            matches = []
            for directory in candidates:
                relative = os.path.relpath(directory or '.', root_dir or '.').split('/')
                if (not relative[0].startswith('..') and len(relative) == len(segments)
                        and all(fnmatch.fnmatchcase(r, g) for r, g in zip(relative, segments))):
                    matches.append(directory)
        for match in matches:
            if match not in found and not any(
                    os.path.normpath(os.path.join(root_dir, e)) == match for e in excluded if isinstance(e, str)):
                found.append(match)
    return found


def publishable_packages(repo, root_manifest, root):
    """([(manifest path, homepage)] for each publishable package, the path of an unreadable member or None).

    The root manifest's own [package], if it has one, and each member of
    its [workspace]. A package is out of scope when it says
    `publish = false`; a member is out of scope when the workspace
    excludes it or does not list it. A member with no manifest, or one
    that is not a package, is skipped, since cargo would refuse the
    workspace. A member whose manifest name is occupied but unreadable
    is returned instead: skipping it could end in `not_applicable` on
    the strength of a file nobody read.
    """
    packages = []
    if isinstance(root.get('package'), dict) and not is_unpublished(root['package'], root):
        packages.append((root_manifest, package_field(root['package'], root, 'homepage')))
    workspace = root.get('workspace')
    if isinstance(workspace, dict):
        root_dir = os.path.dirname(root_manifest)
        for directory in member_directories(repo, root_dir, workspace.get('members') or [],
                                            workspace.get('exclude') or []):
            path = os.path.join(directory, 'Cargo.toml')
            content = repo.read(path)
            if content is None and repo.exists(path):
                return packages, path
            try:
                data = tomllib.loads(content) if content is not None else {}
            except tomllib.TOMLDecodeError:
                continue
            package = data.get('package')
            if isinstance(package, dict) and not is_unpublished(package, root):
                packages.append((path, package_field(package, root, 'homepage')))
    return packages, None


def private_repository(repo, what):
    """Whether GitHub says the repository is private."""
    result = repo.github.api_answer(f'repos/{repo.org}/{repo.name}', what, jq='.private')
    visibility = result.stdout.strip()
    if visibility not in ('true', 'false'):
        raise ToolFailure(f'GitHub did not say whether the repository is private (answered '
                          f'"{visibility or "nothing"}")')
    return visibility == 'true'


class Mach33labsHomepage(Check):
    id = 'mach33labs-homepage'
    spec = 'docs/audits/mach33labs-links.md'
    template = None
    issue_title = 'Website links to mach33labs'
    column = 'GitHub Website'

    def run(self, repo):
        """Check the repository's Website field leads to mach33labs.com.

        Decided in run() rather than applies(): whether the repository
        is private is an API answer, and so is the field.
        """
        result = repo.github.api_answer(
            f'repos/{repo.org}/{repo.name}', 'the repository visibility and Website field',
            jq='{private: .private, homepage: .homepage}')
        try:
            facts = json.loads(result.stdout)
        except ValueError as e:
            raise ToolFailure(f'GitHub answered the repository query with something other than JSON: {e}') from e
        if not isinstance(facts, dict) or not isinstance(facts.get('private'), bool):
            raise ToolFailure('GitHub did not say whether the repository is private')
        if facts['private']:
            return self.skip('Private repository: it has no public Website field for a reader to follow')

        homepage = facts.get('homepage')
        finding = link_finding(repo, homepage, 'The GitHub Website field')
        if finding:
            return self.fail(finding)
        return self.ok(f'The GitHub Website field is {homepage}')


class Mach33labsPackageUrls(Check):
    id = 'mach33labs-package-urls'
    spec = 'docs/audits/mach33labs-links.md'
    template = None
    issue_title = 'Package metadata links to mach33labs'
    column = 'Package URLs'

    def applies(self, repo):
        """Skip a repository with no manifest to read.

        Only presence is asked here. Whether a manifest packages
        anything is decided in run(), which has to read it.
        """
        if repo.exists('pyproject.toml') or repo.props['has_cargo_toml']:
            return None
        return 'No pyproject.toml or Cargo.toml (nothing is published as a package)'

    def run(self, repo):
        """Check each package manifest the repository has links to mach33labs.com.

        Visibility is asked first, as security-policy asks it, so a
        private repository is never judged on a manifest. The sitemap is
        fetched last, and only when a manifest's verdict turns on it.
        """
        if private_repository(repo, 'the repository visibility'):
            return self.skip('Private repository: it has no published package for a reader to follow')

        pending = []
        if repo.exists('pyproject.toml'):
            urls, verdict = self.python_urls(repo)
            if verdict:
                return verdict
            if urls is not NOT_PACKAGING:
                pending.append(('pyproject.toml', urls, python_finding))
        if repo.props['has_cargo_toml']:
            path = rust_root_manifest(repo)
            packages, verdict = self.cargo_packages(repo, path)
            if verdict:
                return verdict
            if packages is not NOT_PACKAGING:
                pending.append((path, packages, cargo_finding))

        if not pending:
            return self.skip('The manifests here declare no published package whose URLs the audit can read '
                             '(tool configuration only, generated, or `publish = false`)')
        findings = []
        for path, value, finder in pending:
            finding = finder(repo, path, value)
            if finding:
                findings.append(finding)
        if findings:
            return self.fail('; '.join(findings))
        return self.ok(f'{", ".join(path for path, _, _ in pending)}: every package URL reaches mach33labs.com '
                       'directly or through a project site that links to it')

    def python_urls(self, repo):
        """(the [project.urls] table or None, or NOT_PACKAGING; a verdict to return instead, or None)."""
        content = repo.read('pyproject.toml')
        if content is None:
            return None, self.unreadable(repo, 'pyproject.toml')
        try:
            data = tomllib.loads(content)
        except tomllib.TOMLDecodeError as e:
            return None, self.fail(f'Could not parse pyproject.toml: {e}')
        project = data.get('project')
        if project is None:
            return NOT_PACKAGING, None
        if not isinstance(project, dict):
            return None, self.fail(f'pyproject.toml declares [project] as a {type(project).__name__}, not a table')
        if 'urls' in (project.get('dynamic') or []):
            return NOT_PACKAGING, None
        urls = project.get('urls')
        if urls is not None and not isinstance(urls, dict):
            return None, self.fail(f'pyproject.toml declares [project.urls] as a {type(urls).__name__}, not a table')
        return urls, None

    def cargo_packages(self, repo, path):
        """(the publishable packages as [(manifest, homepage)] or NOT_PACKAGING; a verdict to return instead)."""
        content = repo.read(path)
        if content is None:
            return None, self.unreadable(repo, path)
        try:
            data = tomllib.loads(content)
        except tomllib.TOMLDecodeError as e:
            return None, self.fail(f'Could not parse {path}: {e}')
        if not isinstance(data.get('package'), dict) and not isinstance(data.get('workspace'), dict):
            return NOT_PACKAGING, None
        packages, unreadable = publishable_packages(repo, path, data)
        if unreadable:
            return None, self.unreadable(repo, unreadable)
        return (packages or NOT_PACKAGING), None


def python_finding(repo, path, urls):
    """Why [project.urls] has no acceptable mach33labs.com entry, or None."""
    covered = covering_sheet(repo)
    alternative = f'{sheet_url(covered)} (or {MACH33LABS_ORIGIN}/work-with-us/ if mach33labs.com has no sheet ' \
                  'for this project)'
    if not urls:
        return f'{path} declares no [project.urls]: add an entry for {alternative}'
    links = [url for url in urls.values() if origin_of(url) == MACH33LABS_ORIGIN]
    if not links:
        return f'{path} [project.urls] has no entry on {MACH33LABS_ORIGIN}/: add one for {alternative}'
    if any(sheet_name(url) == covered.lower() for url in links):
        return None
    if covered.lower() in mach33labs_sheets(repo):
        return (f'{path} [project.urls] links to mach33labs.com but not to its sheet for {sheet_subject(repo)}: '
                f'add {sheet_url(covered)}')
    return None


def cargo_finding(repo, path, packages):
    """Findings for every publishable package whose homepage is not an acceptable link."""
    findings = [link_finding(repo, homepage, f'The homepage in {manifest}') for manifest, homepage in packages]
    findings = [f for f in findings if f]
    if len(findings) > MAX_LISTED:
        findings = findings[:MAX_LISTED] + [f'and {len(findings) - MAX_LISTED} more crates']
    return '; '.join(findings) or None
