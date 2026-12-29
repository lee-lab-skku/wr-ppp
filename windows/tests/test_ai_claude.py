"""Offline Claude provider tests with a local stand-in for the native CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wr import ai_claude


def record(kind, **data):
    return json.dumps({'type': kind, **data}).encode() + b'\n'


def partial(text):
    return record('stream_event', event={
        'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': text}})


class ClaudeTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        self.parts = []

    def fake(self, script, prompt='test', on_delta=None, **options):
        popen = subprocess.Popen

        def launch(command, **kwargs):
            self.command = command
            self.folder = Path(kwargs['cwd'])
            self.assertFalse(any(self.folder.iterdir()))
            self.assertFalse(kwargs['shell'])
            self.assertNotIn('WR_CONFIG', kwargs['env'])
            self.assertNotIn('OPENAI_API_KEY', kwargs['env'])
            self.assertEqual(kwargs['env']['CLAUDE_CONFIG_DIR'], 'example-profile')
            # The venv launcher can start a second process on Windows. Use the
            # actual interpreter so cancellation tests own a single child.
            python = getattr(sys, '_base_executable', sys.executable)
            return popen([python, '-I', '-B', '-c', 'import sys, time, json\n' + script], **kwargs)

        with patch.dict(os.environ, {'WR_CONFIG': 'report', 'OPENAI_API_KEY': 'other',
                                     'CLAUDE_CONFIG_DIR': 'example-profile'}), \
             patch.object(ai_claude, '_executable', return_value='claude.exe'), \
             patch.object(subprocess, 'Popen', side_effect=launch):
            self.assertTrue(ai_claude.detect())
            return ai_claude.run(prompt, on_delta or self.parts.append, self.cancel, **options)

    def test_streams_before_completion_without_duplicate_or_thinking(self):
        prompt = '한국어 초안\nquoted " & | $(echo)\n'
        script = f"""
from pathlib import Path
assert sys.stdin.buffer.read() == {prompt.encode()!r}
sys.stdout.buffer.write({partial('중간')!r})
sys.stdout.flush()
for _ in range(500):
    if Path('seen').exists(): break
    time.sleep(.01)
else: raise RuntimeError('first delta never reached the caller')
print(json.dumps({{'type':'stream_event','event':{{'type':'content_block_delta',
      'delta':{{'type':'thinking_delta','thinking':'private'}}}}}}))
sys.stdout.buffer.write({partial(' 결과')!r})
sys.stdout.buffer.write({record('assistant', message={'content': '중간 결과'})!r})
sys.stdout.buffer.write({record('result', subtype='success', result='중간 결과')!r})
"""
        def on_delta(text):
            self.parts.append(text)
            (self.folder / 'seen').touch()

        self.assertEqual(self.fake(script, prompt, on_delta), '중간 결과')
        self.assertEqual(self.parts, ['중간', ' 결과'])
        self.assertFalse(self.folder.exists())
        self.assertNotIn(prompt, self.command)
        self.assertNotIn('--model', self.command)
        for flag in ('-p', '--verbose', '--include-partial-messages', '--safe-mode',
                     '--strict-mcp-config', '--disable-slash-commands', '--no-session-persistence'):
            self.assertIn(flag, self.command)
        for flag, expected in (('--tools', ''), ('--setting-sources', ''), ('--disallowedTools', 'mcp__*'),
                               ('--output-format', 'stream-json')):
            self.assertEqual(self.command[self.command.index(flag) + 1], expected)
        settings = json.loads(self.command[self.command.index('--settings') + 1])
        self.assertTrue(settings['disableAllHooks'])
        self.assertIn('Read(//**)', settings['permissions']['deny'])

    def test_auth_label_never_includes_private_cli_fields(self):
        for data, expected in [
                ({'loggedIn': True, 'authMethod': 'claude.ai'}, 'claude.ai 로그인'),
                ({'loggedIn': True, 'authMethod': 'api_key'}, 'Anthropic API 키'),
                ({'loggedIn': False}, 'Claude Code 로그인 필요'),
                ({'loggedIn': True, 'authMethod': 'unknown'}, 'Claude Code 인증')]:
            raw = json.dumps(dict(data, email='private', apiKey='private')).encode()
            with patch.object(ai_claude, '_executable', return_value='claude.exe'), \
                    patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, raw)) as run:
                sources = []
                ai_claude.list_models(self.cancel, on_auth=sources.append)
                self.assertEqual(sources, [expected])
                self.assertEqual(run.call_args.args[0][-3:], ['auth', 'status', '--json'])
        with patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('claude', 5)):
            self.assertEqual(ai_claude._auth_source(), 'Claude Code 설치 확인')

    def test_model_choices_and_streamed_status(self):
        with patch.object(subprocess, 'Popen') as launch:
            models = dict(ai_claude.list_models(self.cancel))
            self.assertEqual(set(models), {'sonnet', 'haiku', 'opus', 'fable'})
            self.assertIn('과금', models['fable'])
            launch.assert_not_called()
        statuses = []
        model = 'claude-sonnet-4-6'
        stream = b''.join([
            record('system', subtype='init', tools=[], model=model, cwd='private'),
            record('stream_event', event={'type': 'message_start', 'message': {'model': model}}),
            record('stream_event', event={'type': 'content_block_delta',
                                          'delta': {'type': 'thinking_delta', 'thinking': 'private'}}),
            partial('응답'),
            record('result', subtype='success', result='응답'),
        ])
        self.assertEqual(self.fake(f'sys.stdout.buffer.write({stream!r})', model='sonnet',
                                   on_status=statuses.append), '응답')
        self.assertEqual(self.command[-2:], ['--model', 'sonnet'])
        self.assertEqual(statuses, ['Claude Code 실행 중', '응답 대기 중 · ' + model, '응답 생성 중 · ' + model])
        self.assertEqual(self.parts, ['응답'])
        self.cancel.set()
        self.assertEqual(ai_claude.list_models(self.cancel), [])

    def test_untrusted_model_selection_and_metadata(self):
        with patch.object(subprocess, 'Popen') as launch:
            for model in ['--tools', 'opus --tools Bash', 'custom', ['sonnet']]:
                with self.subTest(model=model), self.assertRaisesRegex(RuntimeError, '목록'):
                    ai_claude.run('test', self.parts.append, self.cancel, model=model)
            launch.assert_not_called()
        statuses = []
        lines = [record('system', subtype='init', model='claude-sonnet-4-6\nsecret'),
                 record('stream_event', event={'type': 'message_start', 'message': {'model': 'private'}}),
                 record('result', subtype='success', result='응답')]
        ai_claude._stream(lines, self.parts.append, statuses.append)
        self.assertEqual(statuses, ['응답 대기 중', '응답 생성 중'])

    def test_escapes_cli_references_and_delivers_result_only_once(self):
        prompt = '/example @C:/reports/private.txt\n한국어 email@example.org'
        script = f"""
data = sys.stdin.buffer.read()
assert b'@' not in data and json.loads(data) == {prompt!r}
sys.stdout.buffer.write({record('result', subtype='success', result='최종')!r})
"""
        self.assertEqual(self.fake(script, prompt), '최종')
        self.assertEqual(self.parts, ['최종'])

    def test_no_partial_or_sensitive_output_on_cli_failure(self):
        for lines, error in [
            ([b'unknown option --safe-mode'], '업데이트'),
            ([partial('미완성')], '완료하지'),
            ([record('system', subtype='init', tools=['Bash'])], '도구'),
            ([record('result', is_error=True, result='not logged in: secret')], '로그인'),
            ([record('result', is_error=True, result='rate limit: secret')], '한도'),
            ([record('result', is_error=True, result='No access to model: secret')], '기본 모델'),
            ([record('result', subtype='success', stop_reason='max_tokens', result='cut')], '길이 제한'),
        ]:
            with self.subTest(error=error), self.assertRaisesRegex(RuntimeError, error) as raised:
                ai_claude._stream(lines, self.parts.append)
            self.assertNotIn('secret', str(raised.exception))

    def test_missing_cli_and_pre_cancelled(self):
        with patch.object(ai_claude, '_executable', return_value=None):
            self.assertFalse(ai_claude.detect())
            with self.assertRaisesRegex(RuntimeError, '찾지 못'):
                ai_claude.run('test', self.parts.append, self.cancel)
            self.cancel.set()
            with self.assertRaisesRegex(RuntimeError, '취소'):
                ai_claude.run('test', self.parts.append, self.cancel)

    def test_cancellation_interrupts_blocked_read(self):
        script = f"sys.stdout.buffer.write({partial('ok')!r}); sys.stdout.flush(); time.sleep(10)"
        with self.assertRaisesRegex(RuntimeError, '취소'):
            self.fake(script, on_delta=lambda _: self.cancel.set())
        self.assertFalse(self.folder.exists())

    def test_timeout_interrupts_blocked_input(self):
        with patch.object(ai_claude, '_TIMEOUT', .2), self.assertRaisesRegex(RuntimeError, '초과'):
            self.fake('time.sleep(10)', '가' * 200_000)
        self.assertFalse(self.folder.exists())


if __name__ == '__main__':
    unittest.main()
