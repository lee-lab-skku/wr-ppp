"""Codex provider tests with local pipes, no login, network or report files."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wr import ai_codex


def event(method, **params):
    return {'method': method, 'params': {'threadId': 'thread', 'turnId': 'turn', **params}}


def bootstrap():
    config = {'web_search': 'disabled', 'features': dict.fromkeys(ai_codex._DISABLED, False), 'model': 'invalid',
              'mcp_servers': {'test.server': {'command': 'private-command', 'enabled': True}}}
    settings = {'thread': {'id': 'thread', 'environments': [], 'ephemeral': True, 'path': None},
                'runtimeWorkspaceRoots': [], 'instructionSources': [], 'modelProvider': 'openai',
                'approvalPolicy': 'never', 'sandbox': {'type': 'readOnly', 'networkAccess': False}}
    catalog = {'data': [{'model': 'hidden', 'hidden': True, 'isDefault': True},
                        {'model': 'quick', 'defaultReasoningEffort': 'low'},
                        {'model': 'recommended', 'isDefault': True,
                         'supportedReasoningEfforts': [{'reasoningEffort': 'low'}]}]}
    return [{'id': 1, 'result': {}}, {'id': 2, 'result': {'account': {'type': 'chatgpt'}}},
            {'id': 3, 'result': {'config': config}}, {'id': 10, 'result': catalog},
            {'id': 4, 'result': settings}, {'id': 5, 'result': {}}]


class FakeProcess:
    def __init__(self, messages):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(b''.join(json.dumps(m).encode() + b'\n' for m in messages))
        self.stopped = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def poll(self):
        return None

    def kill(self):
        self.stopped.set()

    def calls(self):
        return [json.loads(line) for line in self.stdin.getvalue().splitlines()]


class CodexTests(unittest.TestCase):
    def setUp(self):
        self.prompt = '안녕\n" & $(not_a_command) ! %COMSPEC% <report>'
        self.cancel = threading.Event()
        self.output = []
        self.statuses = []

    def run_with(self, process, model=None):
        with patch.object(ai_codex, '_binary', return_value=Path('codex.exe')), \
                patch.object(subprocess, 'Popen', return_value=process) as spawn:
            try:
                return ai_codex.run(self.prompt, self.output.append, self.cancel, model=model,
                                    on_status=self.statuses.append)
            finally:
                self.spawn = spawn

    def discover(self, process, **kwargs):
        with patch.object(ai_codex, '_binary', return_value=Path('codex.exe')), \
                patch.object(subprocess, 'Popen', return_value=process):
            return ai_codex.list_models(self.cancel, **kwargs)

    def test_model_picker_only_exposes_authentication_method(self):
        for kind, label in [('chatgpt', 'ChatGPT 로그인'), ('apiKey', 'OpenAI API 키'), ('unknown', 'Codex 인증')]:
            messages = bootstrap()
            messages[1]['result']['account'] = dict(type=kind, email='private', planType='private')
            sources = []
            self.discover(FakeProcess(messages), on_auth=sources.append)
            self.assertEqual(sources, [label])

    def test_picker_reads_all_pages_without_starting_a_thread(self):
        messages = bootstrap()
        catalog = messages[3]['result']
        catalog['data'][-1]['displayName'] = 'Recommended Model'
        catalog['nextCursor'] = 'more'
        second = {'data': [{'model': 'quick'}, {'model': 'other', 'inputModalities': ['text', 'image']},
                           {'model': 'image-only', 'inputModalities': ['image']}]}
        process = FakeProcess([*messages[:2], messages[3], {'id': 11, 'result': second}])
        self.assertEqual(self.discover(process), [('recommended', 'Recommended Model · 기본'),
                                                  ('quick', 'quick'), ('other', 'other')])
        self.assertEqual([m['method'] for m in process.calls()],
                         ['initialize', 'initialized', 'account/read', 'model/list', 'model/list'])
        self.assertEqual(process.calls()[-1]['params']['cursor'], 'more')
        self.assertTrue(process.stopped.is_set())

    def test_picker_handles_login_pagination_and_timeout(self):
        messages = bootstrap()
        messages[3]['result']['nextCursor'] = 'loop'
        process = FakeProcess([*messages[:2], messages[3], {'id': 11, 'result': messages[3]['result']}])
        with self.assertRaises(RuntimeError):
            self.discover(process)
        self.assertTrue(process.stopped.is_set())
        with self.assertRaisesRegex(RuntimeError, '로그인'):
            self.discover(FakeProcess([messages[0], {'id': 2, 'result': {'account': None}}]))
        with patch.object(ai_codex, '_CATALOG_TIMEOUT', 0):
            timed_out = FakeProcess([])
            with self.assertRaisesRegex(RuntimeError, '초과'):
                self.discover(timed_out)
            self.assertTrue(timed_out.stopped.is_set())
        self.cancel.set()
        with self.assertRaisesRegex(RuntimeError, '취소'):
            self.discover(FakeProcess([]))

    def test_progress_uses_events_and_model_without_diagnostics_or_reasoning(self):
        process = FakeProcess(bootstrap() + [
            event('turn/started', turn={'status': 'inProgress'}),
            event('item/started', item={'type': 'reasoning', 'text': 'private'}),
            event('error', willRetry=True, error={'message': 'private'}),
            event('model/rerouted', toModel='backup', reason='private'),
            event('item/agentMessage/delta', itemId='a', delta='a'),
            event('item/agentMessage/delta', itemId='a', delta='b'),
            event('turn/completed', turn={'status': 'completed'}),
        ])
        self.assertEqual(self.run_with(process), 'ab')
        self.assertEqual(self.statuses, [
            'Codex 연결 중', '로그인 확인 중', '모델 확인 중', 'recommended · 요청 전송 중',
            'recommended · 응답 준비 중', 'recommended · 재연결 중', 'backup · 모델 전환 중', 'backup · 답변 작성 중',
        ])
        self.assertEqual(self.output, ['a', 'b'])

    def test_stream_and_isolation(self):
        process = FakeProcess(bootstrap() + [
            event('item/started', item={'id': 'c', 'type': 'agentMessage', 'phase': 'commentary'}),
            event('item/agentMessage/delta', itemId='c', delta='preamble'),
            event('item/agentMessage/delta', itemId='other', delta='other', threadId='wrong'),
            event('item/started', item={'id': 'a', 'type': 'agentMessage', 'phase': 'final_answer'}),
            event('item/agentMessage/delta', itemId='a', delta='보고'),
            event('item/agentMessage/delta', itemId='a', delta='서'),
            event('item/completed', item={'id': 'a', 'type': 'agentMessage', 'text': '보고서 수정'}),
            event('turn/completed', turn={'status': 'completed'}),
        ])
        self.assertEqual(self.run_with(process), '보고서 수정')
        self.assertEqual(self.output, ['보고', '서', ' 수정'])
        self.assertTrue(process.stopped.is_set())
        (args,), kwargs = self.spawn.call_args
        self.assertEqual(args[:4], ['codex.exe', 'app-server', '--listen', 'stdio://'])
        self.assertNotIn(self.prompt, args)
        self.assertFalse(kwargs.get('shell'))
        self.assertFalse(Path(kwargs['cwd']).exists())
        workspace = json.dumps(str(Path(kwargs['cwd']).resolve()), ensure_ascii=False)
        self.assertIn('sqlite_home=' + workspace, args)
        self.assertIn('log_dir=' + workspace, args)
        self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
        for name in ('shell_tool', 'apps', 'plugins', 'hooks', 'multi_agent', 'computer_use'):
            self.assertIn('features.' + name + '=false', args)
        calls = {msg['method']: msg['params'] for msg in process.calls()}
        thread = calls['thread/start']
        self.assertEqual(thread['model'], 'recommended')
        self.assertTrue(thread['ephemeral'])
        self.assertEqual(thread['environments'], [])
        self.assertEqual(thread['sandbox'], 'read-only')
        self.assertEqual(thread['approvalPolicy'], 'never')
        self.assertEqual(thread['config']['mcp_servers'], {'test.server': {'enabled': False}})
        self.assertNotIn('private-command', str(calls))
        self.assertEqual(calls['turn/start'], {'input': [{'type': 'text', 'text': self.prompt}],
                                              'threadId': 'thread', 'environments': [],
                                              'model': 'recommended', 'effort': 'low'})

    def test_catalog_pagination_fallback_and_manual_override(self):
        for expected in ('later-default', 'quick', 'slow'):
            with self.subTest(expected=expected):
                messages = bootstrap()
                messages[3]['result'] = {'data': [{'model': 'slow'}, {'model': 'quick',
                                           'defaultReasoningEffort': 'low'}], 'nextCursor': 'next'}
                messages.insert(4, {'id': 11, 'result': {'data': [
                    {'model': 'no-text', 'isDefault': True, 'inputModalities': ['image']},
                    {'model': 'later-default', 'isDefault': expected != 'quick'}]}})
                process = FakeProcess(messages + [event('item/agentMessage/delta', itemId='a', delta='ok'),
                                                   event('turn/completed', turn={'status': 'completed'})])
                self.assertEqual(self.run_with(process, ' slow ' if expected == 'slow' else None), 'ok')
                calls = {msg['method']: msg['params'] for msg in process.calls()}
                self.assertEqual(calls['thread/start']['model'], expected)
                self.assertEqual(calls['turn/start']['model'], expected)
                self.assertNotIn('effort', calls['turn/start'])
                self.assertEqual(calls['model/list']['cursor'], 'next')

    def test_stale_or_hidden_model_never_sends_text(self):
        for choice in ('unavailable', 'hidden'):
            process = FakeProcess(bootstrap())
            with self.assertRaisesRegex(RuntimeError, '선택한 Codex 모델'):
                self.run_with(process, choice)
            self.assertNotIn('thread/start', [m['method'] for m in process.calls()])

    def test_expired_login_and_usage_errors_are_sanitized(self):
        for code, problem in [('unauthorized', '로그인'), ('usageLimitExceeded', '사용량')]:
            error = {'message': 'private', 'codexErrorInfo': code}
            for failure in [event('error', error=error, willRetry=False),
                            event('turn/completed', turn={'status': 'failed', 'error': error})]:
                with self.assertRaisesRegex(RuntimeError, problem) as raised:
                    self.run_with(FakeProcess(bootstrap() + [failure]))
                self.assertNotIn('private', str(raised.exception))

    def test_no_visible_models_blocks_submission(self):
        messages = bootstrap()
        messages[3]['result'] = {'data': []}
        process = FakeProcess(messages)
        with self.assertRaisesRegex(RuntimeError, '모델'):
            self.run_with(process)
        self.assertNotIn('turn/start', [msg['method'] for msg in process.calls()])

    def test_complete_item_or_delta_only(self):
        for item in (event('item/completed', item={'id': 'a', 'type': 'agentMessage', 'text': '안녕하세요'}),
                     event('item/agentMessage/delta', itemId='a', delta='안녕하세요')):
            with self.subTest(item=item):
                self.output.clear()
                process = FakeProcess(bootstrap() + [item, event('turn/completed', turn={'status': 'completed'})])
                self.assertEqual(self.run_with(process), '안녕하세요')
                self.assertEqual(self.output, ['안녕하세요'])

    def test_missing_account_and_failed_isolation_block_prompt(self):
        for field, unsafe in [('account', None), ('web_search', 'live'),
                              ('instructionSources', ['AGENTS.md']), ('environments', ['local']),
                              ('ephemeral', False), ('networkAccess', True)]:
            with self.subTest(field=field):
                messages = bootstrap()
                thread = messages[4]['result']
                for section in (messages[1]['result'], messages[2]['result']['config'],
                                thread, thread['thread'], thread['sandbox']):
                    if field in section:
                        section[field] = unsafe
                process = FakeProcess(messages)
                with self.assertRaisesRegex(RuntimeError, '로그인|작업 환경'):
                    self.run_with(process)
                self.assertNotIn('turn/start', [msg['method'] for msg in process.calls()])

    def test_failure_and_tools_never_return_partial_text(self):
        for failure in ({'id': 5, 'error': {'message': 'secret'}},
                        {'method': 'request', 'id': 10, 'params': {'secret': 'secret'}},
                        event('item/started', item={'type': 'commandExecution', 'command': 'secret'}),
                        event('turn/completed', turn={'status': 'failed', 'error': 'secret'})):
            process = FakeProcess(bootstrap() + [event('item/agentMessage/delta', itemId='a', delta='한'), failure])
            with self.assertRaises(RuntimeError) as raised:
                self.run_with(process)
            self.assertNotIn('secret', str(raised.exception))
            self.assertTrue(process.stopped.is_set())

    def test_cancel_before_spawn_and_during_blocked_read(self):
        process = FakeProcess([])
        self.cancel.set()
        with self.assertRaisesRegex(RuntimeError, '취소'):
            self.run_with(process)
        self.spawn.assert_not_called()
        self.cancel.clear()

        def blocked(limit):
            self.cancel.set()
            process.stopped.wait(2)
            return b''

        process.stdout.readline = blocked
        with self.assertRaisesRegex(RuntimeError, '취소'):
            self.run_with(process)
        self.assertTrue(process.stopped.is_set())

    def test_cancel_during_model_lookup_prevents_prompt(self):
        process = FakeProcess(bootstrap())
        read = process.stdout.readline

        def cancel_after_catalog(limit):
            line = read(limit)
            if json.loads(line)['id'] == 10:
                self.cancel.set()
            return line

        process.stdout.readline = cancel_after_catalog
        with self.assertRaisesRegex(RuntimeError, '취소'):
            self.run_with(process)
        self.assertNotIn('thread/start', [m['method'] for m in process.calls()])
        self.assertTrue(process.stopped.is_set())

    def test_npm_wrapper_resolves_to_binary_without_cmd(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, PATH=tmp):
            root = Path(tmp)
            (root / 'codex.cmd').write_text('do not execute')
            self.assertFalse(ai_codex.detect())
            binary = root / ('node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/'
                             'vendor/x86_64-pc-windows-msvc/bin/codex.exe')
            binary.parent.mkdir(parents=True)
            binary.touch()
            self.assertTrue(ai_codex.detect())
            self.assertEqual(ai_codex._binary(), binary)


if __name__ == '__main__':
    unittest.main()
