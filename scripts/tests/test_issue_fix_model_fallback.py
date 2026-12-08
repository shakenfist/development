#!/usr/bin/env python3

"""Tests for the model wrapper in the issue-fix template.

Only the prompt delivery is tested here, because that is the part with a
failure mode that is silent in both directions. A prompt passed as a
claude argument is capped by the kernel at MAX_ARG_STRLEN -- a hard 128KiB
no ulimit raises -- and an argument over it does not truncate: the exec
fails with E2BIG and no model runs at all. The caller sees an empty answer
and blames the model. --prompt-file hands the prompt to claude on stdin
instead, and the second silent failure lives there: the wrapper may run
claude more than once as it falls back through the model list, and a
prompt delivered as a stream rather than a path is drained by the first
attempt, leaving the fallback model with nothing.

The wrapper is run for real with claude replaced by a stub on PATH which
records the arguments and the stdin it was given. The last class guards
the seam: a wrapper option the workflow does not use protects nothing.

Ported from shakenfist/shakenfist's tests of its own copy, where the
option was first written.

Run with: python3 scripts/tests/test_issue_fix_model_fallback.py
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
TEMPLATE_DIR = os.path.join(REPO_ROOT, 'templates', 'issue-fix')
WRAPPER = os.path.join(TEMPLATE_DIR, 'claude-model-fallback.sh')
WORKFLOW = os.path.join(TEMPLATE_DIR, 'issue-fix.yml')

# A stub claude. Records how it was called, answers in the JSON shape the
# wrapper parses, and reports the models OUT_OF_CREDIT names as out of
# subscription credit -- an HTTP 429.
CLAUDE_STUB = '''#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
model = args[args.index('--model') + 1]
prompt = sys.stdin.read()

with open(os.environ['STUB_RECORD'], 'a') as f:
    f.write(json.dumps({'model': model, 'args': args, 'stdin': prompt}) + '\\n')

if model in os.environ.get('OUT_OF_CREDIT', '').split(','):
    print(json.dumps({
        'is_error': True, 'total_cost_usd': 0, 'api_error_status': 429,
        'result': "You've reached your %s limit." % model}))
    sys.exit(0)

print(json.dumps({
    'is_error': False, 'api_error_status': None,
    'result': 'the model saw %d bytes' % len(prompt)}))
'''

# Bigger than the kernel's cap on a single argument.
PROMPT = 'Fix this issue.\n' + ('x' * 200000)


@unittest.skipUnless(shutil.which('jq'), 'the wrapper needs jq')
class PromptFileTest(unittest.TestCase):
    def setUp(self):
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tempdir = self._tempdir.name

        self.record = os.path.join(self.tempdir, 'calls.jsonl')
        self.prompt_file = os.path.join(self.tempdir, 'prompt.txt')
        with open(self.prompt_file, 'w') as f:
            f.write(PROMPT)

        self.bin = os.path.join(self.tempdir, 'bin')
        os.makedirs(self.bin)
        stub = os.path.join(self.bin, 'claude')
        with open(stub, 'w') as f:
            f.write(CLAUDE_STUB)
        os.chmod(stub, 0o755)

    def run_wrapper(self, args, out_of_credit=''):
        environment = dict(os.environ)
        environment.update({
            'PATH': '%s:%s' % (self.bin, os.environ['PATH']),
            'STUB_RECORD': self.record,
            'OUT_OF_CREDIT': out_of_credit,
        })
        return subprocess.run(
            [WRAPPER] + args, capture_output=True, text=True,
            env=environment, stdin=subprocess.DEVNULL, timeout=60)

    def calls(self):
        if not os.path.exists(self.record):
            return []
        with open(self.record) as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_the_wrapper_is_executable(self):
        # The workflow runs its copy directly, and git records the mode.
        self.assertTrue(os.access(WRAPPER, os.X_OK))

    def test_a_prompt_file_reaches_the_model_on_stdin(self):
        # And not in the argument vector, which is where the kernel's 128KiB
        # cap on a single argument applies.
        proc = self.run_wrapper([
            '--models', 'model-a', '--prompt-file', self.prompt_file,
            '--', '--output-format', 'text'])
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn('the model saw %d bytes' % len(PROMPT), proc.stdout)

        call = self.calls()[0]
        self.assertEqual(PROMPT, call['stdin'])
        for arg in call['args']:
            self.assertNotIn('Fix this issue', arg)

    def test_the_fallback_model_gets_the_prompt_too(self):
        # The reason the option takes a path and the redirect is made again
        # for each attempt: one stream shared by the whole loop is drained by
        # the first model, and the fallback then runs against an empty prompt
        # and answers confidently about nothing.
        proc = self.run_wrapper(
            ['--models', 'model-a,model-b', '--prompt-file', self.prompt_file,
             '--quiet', '--', '--output-format', 'text'],
            out_of_credit='model-a')
        self.assertEqual(0, proc.returncode, proc.stderr)

        calls = self.calls()
        self.assertEqual(['model-a', 'model-b'], [c['model'] for c in calls])
        for call in calls:
            self.assertEqual(PROMPT, call['stdin'])

    def test_an_unreadable_prompt_file_is_a_usage_error(self):
        # Rather than a model run with an empty prompt, which is the failure
        # this option exists to prevent.
        proc = self.run_wrapper([
            '--models', 'model-a', '--prompt-file',
            os.path.join(self.tempdir, 'no-such-file'),
            '--', '--output-format', 'text'])
        self.assertEqual(2, proc.returncode)
        self.assertIn('cannot be read', proc.stderr)
        self.assertEqual([], self.calls())


class WorkflowSeamTest(unittest.TestCase):
    def setUp(self):
        with open(WORKFLOW) as f:
            self.workflow = f.read()

    def test_the_workflow_passes_the_prompt_by_file(self):
        self.assertIn(
            '--prompt-file ${{ runner.temp }}/claude-prompt.txt', self.workflow)

    def test_the_prompt_is_not_passed_as_an_argument(self):
        self.assertNotIn('"$(cat ${{ runner.temp }}/claude-prompt.txt)"',
                         self.workflow)


if __name__ == '__main__':
    unittest.main()
