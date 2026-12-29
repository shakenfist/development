#!/usr/bin/env python3

"""Tests for the criteria in audit/checks/mach33labs_links.py.

Run with: python3 scripts/tests/test_mach33labs_links.py
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.check import ToolFailure  # noqa: E402
from audit.checks import mach33labs_links as links  # noqa: E402
from audit.github import CompletedCommand, FakeGitHub  # noqa: E402
from audit.repo import Repo  # noqa: E402
from audit.web import MAX_BYTES, FakeWeb, WebResponse  # noqa: E402
from tests.base import CheckTestCase  # noqa: E402

SITEMAP = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    '  <url><loc>https://mach33labs.com/</loc></url>\n'
    '  <url><loc>https://mach33labs.com/work-with-us/</loc></url>\n'
    '  <url><loc>https://mach33labs.com/projects/</loc></url>\n'
    '  <url><loc>https://mach33labs.com/projects/testrepo/</loc></url>\n'
    '  <url><loc>https://mach33labs.com/projects/Other/</loc><lastmod>2026-12-01</lastmod></url>\n'
    '  <url><loc>https://mach33labs.com/projects/deep/er/</loc></url>\n'
    '  <url><loc>https://example.com/projects/elsewhere/</loc></url>\n'
    '</urlset>\n'
)
NO_SHEET = SITEMAP.replace('  <url><loc>https://mach33labs.com/projects/testrepo/</loc></url>\n', '')
SHEET = 'https://mach33labs.com/projects/testrepo/'
#: The sheet of the project a covered repository belongs to, which the
#: sitemap above has and testrepo's own name does not reach.
OTHER_SHEET = 'https://mach33labs.com/projects/other/'


def web_with(sitemap=SITEMAP):
    return FakeWeb({links.SITEMAP_URL: WebResponse(200, sitemap.encode())})


class SitemapParsingTest(unittest.TestCase):
    def test_sheets_are_the_single_segment_project_pages_on_mach33labs(self):
        self.assertEqual({'testrepo', 'other'}, links.sheets_in_sitemap(SITEMAP))

    def test_a_sitemap_without_a_namespace_is_read(self):
        self.assertEqual(
            {'a'}, links.sheets_in_sitemap('<urlset><url><loc>https://mach33labs.com/projects/a</loc></url></urlset>'))

    def test_something_that_is_not_a_urlset_is_a_tool_failure(self):
        for text in ('not xml', '<!DOCTYPE urlset [<!ENTITY a "b">]><urlset/>'):
            with self.subTest(text=text):
                with self.assertRaises(ToolFailure) as caught:
                    links.sheets_in_sitemap(text)
                self.assertTrue(caught.exception.transient)

    def test_a_sitemap_index_is_a_permanent_tool_failure(self):
        with self.assertRaises(ToolFailure) as caught:
            links.sheets_in_sitemap('<sitemapindex/>')
        self.assertFalse(caught.exception.transient)

    def test_origin_and_sheet_name_are_strict(self):
        self.assertEqual('https://mach33labs.com', links.origin_of('HTTPS://Mach33Labs.com/x'))
        self.assertIsNone(links.origin_of('mach33labs.com'))
        self.assertIsNone(links.origin_of(None))
        self.assertEqual('instar', links.sheet_name('https://mach33labs.com/projects/Instar/?x=1#y'))
        self.assertIsNone(links.sheet_name('http://mach33labs.com/projects/instar/'))
        self.assertIsNone(links.sheet_name('https://www.mach33labs.com/projects/instar/'))
        self.assertIsNone(links.sheet_name('https://mach33labs.com.evil.example/projects/instar/'))
        self.assertIsNone(links.sheet_name('https://mach33labs.com@evil.example/projects/instar/'))
        self.assertIsNone(links.sheet_name('https://mach33labs.com/projects/'))


class WebSeamTest(unittest.TestCase):
    def test_an_oversized_body_is_a_tool_failure(self):
        web = FakeWeb({'https://x/': WebResponse(200, b'a' * (MAX_BYTES + 1))})
        with self.assertRaises(ToolFailure):
            web.answer('https://x/', 'a page')


class LinkTestCase(CheckTestCase):
    def run_check(self, github=None, web=None, name='testrepo', **props):
        instance = self.check_class()
        if not os.path.isdir(os.path.join(self.fixture.path, '.git')):
            self.fixture.init_git()
        self.fixture.git('add', '-A')
        detected = Repo(self.fixture.path, name).props
        detected.update(props)
        self.web = web if web is not None else web_with()
        repo = Repo(self.fixture.path, name, github=github if github is not None else FakeGitHub(), props=detected,
                    web=self.web)
        reason = instance.applies(repo)
        if reason is not None:
            return instance.skip(reason)
        return instance.run(repo)


class HomepageTest(LinkTestCase):
    check_class = links.Mach33labsHomepage
    KEY = 'api repos/shakenfist/testrepo --jq {private: .private, homepage: .homepage}'

    def github(self, homepage, private=False):
        return FakeGitHub({self.KEY: CompletedCommand(stdout=json.dumps({'private': private, 'homepage': homepage}))})

    def test_the_sheet_passes_without_reading_the_sitemap(self):
        web = FakeWeb()
        self.assert_pass(self.run_check(self.github(SHEET), web))
        self.assertEqual([], web.calls)

    def test_the_home_page_passes_when_there_is_no_sheet(self):
        self.assert_pass(self.run_check(self.github('https://mach33labs.com/'), web_with(NO_SHEET)))

    def test_another_projects_sheet_fails_even_when_this_one_has_none(self):
        web = FakeWeb()
        self.assert_fail(self.run_check(self.github('https://mach33labs.com/projects/ryll/'), web),
                         containing='not for testrepo')
        self.assertEqual([], web.calls)

    def test_the_covering_projects_sheet_passes_and_the_repositorys_own_name_no_longer_does(self):
        """The override moves the sheet a repository must link, rather than adding a second one.

        kerbside-client is documented and supported as part of
        kerbside, so its Website field points at kerbside's sheet. Both
        halves matter: the covering sheet passes without the sitemap,
        and a sheet named for the repository itself -- which the site
        does not publish, and which a reader following it would find a
        404 at -- stops passing.
        """
        web = FakeWeb()
        self.assert_pass(self.run_check(self.github(OTHER_SHEET), web, mach33labs_sheet='other'))
        self.assertEqual([], web.calls)
        self.assert_fail(self.run_check(self.github(SHEET), FakeWeb(), mach33labs_sheet='other'),
                         containing='not for testrepo, which other covers')

    def test_a_covered_repository_is_sent_to_the_covering_sheet_from_the_home_page(self):
        self.assert_fail(self.run_check(self.github('https://mach33labs.com/'), web_with(NO_SHEET),
                                        mach33labs_sheet='other'),
                         containing=f'has a sheet for other: use {OTHER_SHEET}')

    def test_the_home_page_fails_when_there_is_a_sheet(self):
        self.assert_fail(self.run_check(self.github('https://mach33labs.com/'), web_with()), containing=SHEET)

    def test_a_linking_project_site_passes_without_reading_the_sitemap(self):
        web = FakeWeb()
        self.assert_pass(self.run_check(self.github('https://shakenfist.com/docs/'), web))
        self.assertEqual([], web.calls)

    def test_a_project_site_that_is_not_known_to_link_fails(self):
        self.assert_fail(self.run_check(self.github('https://example.com/'), FakeWeb()), containing='neither on')

    def test_a_lookalike_host_fails(self):
        for url in ('https://mach33labs.com.evil.example/', 'https://www.shakenfist.com/',
                    'http://mach33labs.com/projects/testrepo/'):
            with self.subTest(url=url):
                self.assert_fail(self.run_check(self.github(url), FakeWeb()))

    def test_an_unset_or_empty_field_fails_without_reading_the_sitemap(self):
        for homepage in (None, '', '  '):
            with self.subTest(homepage=homepage):
                web = FakeWeb()
                self.assert_fail(self.run_check(self.github(homepage), web), containing='is not set')
                self.assertEqual([], web.calls)

    def test_the_sitemap_is_fetched_once_per_repo(self):
        web = web_with(NO_SHEET)
        repo = Repo(self.fixture.path, 'testrepo', github=self.github('https://mach33labs.com/'), web=web)
        self.assert_pass(self.check_class().run(repo))
        self.assert_pass(self.check_class().run(repo))
        self.assertEqual(1, len(web.calls))

    def test_a_private_repository_is_not_applicable(self):
        self.assert_skip(self.run_check(self.github(None, private=True), FakeWeb()), containing='Private')

    def test_a_sitemap_that_will_not_answer_is_a_tool_failure_not_a_finding(self):
        for web in (FakeWeb(), FakeWeb({links.SITEMAP_URL: WebResponse(503)}),
                    FakeWeb({links.SITEMAP_URL: OSError('boom')})):
            with self.subTest(web=web.responses):
                error = self.assert_tool_failure(
                    lambda web=web: self.run_check(self.github('https://mach33labs.com/'), web),
                    containing=links.SITEMAP_URL)
                self.assertTrue(error.transient)

    def test_an_api_failure_is_a_tool_failure(self):
        self.assert_tool_failure(lambda: self.run_check(FakeGitHub(), FakeWeb()))

    def test_an_answer_that_is_not_json_is_a_tool_failure(self):
        github = FakeGitHub({self.KEY: CompletedCommand(stdout='nope')})
        self.assert_tool_failure(lambda: self.run_check(github, FakeWeb()))


class PackageUrlsTest(LinkTestCase):
    check_class = links.Mach33labsPackageUrls
    PRIVATE = 'api repos/shakenfist/testrepo --jq .private'

    def github(self, private='false'):
        return FakeGitHub({self.PRIVATE: CompletedCommand(stdout=f'{private}\n')})

    def pyproject(self, urls):
        body = '[project]\nname = "x"\nversion = "1"\n'
        if urls is not None:
            body += '[project.urls]\n' + ''.join(f'"{k}" = "{v}"\n' for k, v in urls.items())
        self.fixture.write('pyproject.toml', body)

    def test_no_manifest_is_not_applicable(self):
        self.assert_skip(self.run_check(), containing='No pyproject.toml or Cargo.toml')

    def test_a_tool_only_pyproject_is_not_applicable(self):
        self.fixture.write('pyproject.toml', '[tool.black]\nline-length = 120\n')
        self.assert_skip(self.run_check(self.github()), containing='tool configuration only')

    def test_dynamic_urls_are_not_applicable(self):
        self.fixture.write('pyproject.toml', '[project]\nname = "x"\ndynamic = ["urls"]\n')
        self.assert_skip(self.run_check(self.github()))

    def test_the_sheet_beside_another_homepage_passes(self):
        self.pyproject({'Homepage': 'https://shakenfist.com', 'Support': SHEET})
        web = FakeWeb()
        self.assert_pass(self.run_check(self.github(), web))
        self.assertEqual([], web.calls)

    def test_a_linking_homepage_is_not_enough_for_pyproject(self):
        self.pyproject({'Homepage': 'https://shakenfist.com'})
        self.assert_fail(self.run_check(self.github(), FakeWeb()), containing='no entry on https://mach33labs.com/')

    def test_no_urls_at_all_fails(self):
        self.pyproject(None)
        self.assert_fail(self.run_check(self.github(), FakeWeb()), containing='declares no [project.urls]')

    def test_any_mach33labs_url_passes_when_there_is_no_sheet(self):
        self.pyproject({'Support': 'https://mach33labs.com/work-with-us/'})
        self.assert_pass(self.run_check(self.github(), web_with(NO_SHEET)))

    def test_a_non_sheet_mach33labs_url_fails_when_there_is_a_sheet(self):
        self.pyproject({'Support': 'https://mach33labs.com/work-with-us/'})
        self.assert_fail(self.run_check(self.github(), web_with()), containing=SHEET)

    def test_project_urls_take_the_covering_sheet_instead_of_the_repositorys_own(self):
        self.pyproject({'mach33labs': OTHER_SHEET})
        web = FakeWeb()
        self.assert_pass(self.run_check(self.github(), web, mach33labs_sheet='other'))
        self.assertEqual([], web.calls)
        self.pyproject({'mach33labs': 'https://mach33labs.com/work-with-us/'})
        self.assert_fail(self.run_check(self.github(), web_with(NO_SHEET), mach33labs_sheet='other'),
                         containing=f'sheet for testrepo, which other covers: add {OTHER_SHEET}')

    def test_a_private_repository_is_not_applicable(self):
        self.pyproject(None)
        self.assert_skip(self.run_check(self.github('true'), FakeWeb()), containing='Private')

    def test_an_unreadable_pyproject_fails_naming_it(self):
        os.makedirs(os.path.join(self.fixture.path, 'pyproject.toml'))
        self.assert_unreadable(self.run_check(self.github(), FakeWeb()), 'pyproject.toml')

    def test_a_malformed_project_table_fails_naming_the_type(self):
        for text, expected in (('project = "x"\n', '[project] as a str'),
                               ('[project]\nname = "x"\nurls = "x"\n', '[project.urls] as a str')):
            with self.subTest(text=text):
                self.fixture.write('pyproject.toml', text)
                self.assert_fail(self.run_check(self.github(), FakeWeb()), containing=expected)

    def test_a_malformed_pyproject_fails(self):
        self.fixture.write('pyproject.toml', '[project\n')
        self.assert_fail(self.run_check(self.github(), FakeWeb()), containing='Could not parse pyproject.toml')

    def test_a_sitemap_failure_is_a_tool_failure_only_when_the_verdict_needs_it(self):
        self.pyproject({'Support': 'https://mach33labs.com/work-with-us/'})
        self.assert_tool_failure(lambda: self.run_check(self.github(), FakeWeb()))
        self.pyproject({'Support': SHEET})
        self.assert_pass(self.run_check(self.github(), FakeWeb()))

    def cargo(self, text, path='Cargo.toml'):
        self.fixture.write(path, text)

    def test_a_cargo_homepage_follows_the_homepage_rule(self):
        cases = (
            ('https://shakenfist.com/', NO_SHEET, True),
            (SHEET, SITEMAP, True),
            ('https://mach33labs.com/', NO_SHEET, True),
            ('https://mach33labs.com/', SITEMAP, False),
            ('https://github.com/shakenfist/testrepo', SITEMAP, False),
        )
        for homepage, sitemap, passes in cases:
            with self.subTest(homepage=homepage, sitemap=sitemap == SITEMAP):
                self.cargo(f'[package]\nname = "x"\nhomepage = "{homepage}"\n')
                result = self.run_check(self.github(), web_with(sitemap))
                self.assertEqual('pass' if passes else 'fail', result['status'], result['details'])

    def test_a_cargo_manifest_without_a_homepage_fails(self):
        self.cargo('[package]\nname = "x"\n')
        self.assert_fail(self.run_check(self.github(), FakeWeb()), containing='Cargo.toml is not set')

    WORKSPACE = '[workspace]\nmembers = ["a", "crates/*"]\nexclude = ["crates/skip"]\n'

    def member(self, path, text):
        self.cargo(text, f'{path}/Cargo.toml')

    def test_every_publishable_member_must_have_an_acceptable_homepage(self):
        self.cargo(self.WORKSPACE + '[workspace.package]\nhomepage = "https://shakenfist.com"\n')
        self.member('a', '[package]\nname = "a"\nhomepage.workspace = true\n')
        self.member('crates/b', '[package]\nname = "b"\nhomepage = "https://mach33labs.com/"\n')
        self.assert_pass(self.run_check(self.github(), web_with(NO_SHEET)))
        self.member('crates/c', '[package]\nname = "c"\nhomepage = "https://github.com/x/y"\n')
        result = self.assert_fail(self.run_check(self.github(), web_with(NO_SHEET)), containing='crates/c/Cargo.toml')
        self.assertNotIn('a/Cargo.toml', result['details'])

    def test_a_member_without_a_homepage_fails_when_the_workspace_has_none_to_inherit(self):
        self.cargo(self.WORKSPACE + '[workspace.package]\nrepository = "https://github.com/x/y"\n')
        self.member('a', '[package]\nname = "a"\nhomepage.workspace = true\n')
        self.assert_fail(self.run_check(self.github(), FakeWeb()), containing='a/Cargo.toml is not set')

    def test_unpublished_excluded_and_unlisted_crates_are_out_of_scope(self):
        self.cargo(self.WORKSPACE)
        self.member('a', '[package]\nname = "a"\npublish = false\n')
        self.member('crates/skip', '[package]\nname = "s"\n')
        self.member('crates/none', '[package]\nname = "n"\npublish = []\n')
        self.member('elsewhere', '[package]\nname = "e"\n')
        self.member('crates/deep/er', '[package]\nname = "d"\n')
        self.assert_skip(self.run_check(self.github(), FakeWeb()), containing='publish = false')

    def test_a_workspace_that_says_publish_false_is_followed(self):
        self.cargo(self.WORKSPACE + '[workspace.package]\npublish = false\n')
        self.member('a', '[package]\nname = "a"\npublish.workspace = true\n')
        self.assert_skip(self.run_check(self.github(), FakeWeb()))

    def test_a_virtual_workspace_with_no_members_is_not_applicable(self):
        self.cargo('[workspace]\nmembers = []\n')
        self.assert_skip(self.run_check(self.github(), FakeWeb()))

    def test_the_root_package_of_a_workspace_is_checked_too(self):
        self.cargo('[workspace]\nmembers = []\n[package]\nname = "x"\n')
        self.assert_fail(self.run_check(self.github(), FakeWeb()), containing='Cargo.toml is not set')

    def test_a_workspace_under_src_is_read_with_members_relative_to_it(self):
        self.cargo('[workspace]\nmembers = ["vmm"]\n', 'src/Cargo.toml')
        self.member('src/vmm', '[package]\nname = "instar"\nhomepage = "https://github.com/shakenfist/instar"\n')
        self.assert_fail(self.run_check(self.github(), FakeWeb()), containing='src/vmm/Cargo.toml')

    def test_many_failing_crates_are_summarised(self):
        self.cargo('[workspace]\nmembers = ["crates/*"]\n')
        for n in range(8):
            self.member(f'crates/c{n}', f'[package]\nname = "c{n}"\n')
        result = self.assert_fail(self.run_check(self.github(), FakeWeb()))
        self.assertIn('and 3 more crates', result['details'])

    def test_side_workspaces_beside_the_root_workspace_are_not_read(self):
        self.cargo('[workspace]\nmembers = ["a"]\n[workspace.package]\nhomepage = "https://shakenfist.com"\n',
                   'src/Cargo.toml')
        self.member('src/a', '[package]\nname = "a"\nhomepage.workspace = true\n')
        self.cargo('[package]\nname = "p"\n', 'prototypes/helloworld/Cargo.toml')
        self.cargo('[package]\nname = "g"\n', 'crates/guest-protocol/Cargo.toml')
        self.assert_pass(self.run_check(self.github(), FakeWeb()))

    def test_a_malformed_or_unreadable_cargo_manifest_fails(self):
        self.cargo('[package\n')
        self.assert_fail(self.run_check(self.github(), FakeWeb()), containing='Could not parse Cargo.toml')
        os.remove(os.path.join(self.fixture.path, 'Cargo.toml'))
        os.makedirs(os.path.join(self.fixture.path, 'Cargo.toml'))
        self.assert_unreadable(self.run_check(self.github(), FakeWeb()), 'Cargo.toml')

    def test_an_unreadable_member_manifest_fails_rather_than_skipping(self):
        self.cargo('[workspace]\nmembers = ["a"]\n')
        os.makedirs(os.path.join(self.fixture.path, 'a', 'Cargo.toml'))
        self.assert_unreadable(self.run_check(self.github(), FakeWeb()), 'a/Cargo.toml')

    def test_both_manifests_must_pass(self):
        self.pyproject({'Support': SHEET})
        self.cargo('[package]\nname = "x"\n')
        result = self.assert_fail(self.run_check(self.github(), FakeWeb()))
        self.assertIn('Cargo.toml is not set', result['details'])
        self.assertNotIn('pyproject.toml', result['details'])
        self.cargo('[package]\nname = "x"\nhomepage = "https://shakenfist.com"\n')
        self.assert_pass(self.run_check(self.github(), FakeWeb()))

    def test_both_failing_are_both_reported(self):
        self.pyproject(None)
        self.cargo('[package]\nname = "x"\n')
        result = self.assert_fail(self.run_check(self.github(), FakeWeb()))
        self.assertIn('pyproject.toml declares no', result['details'])
        self.assertIn('Cargo.toml is not set', result['details'])


if __name__ == '__main__':
    unittest.main()
