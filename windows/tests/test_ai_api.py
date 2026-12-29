"""Offline tests of API providers and the OAuth client's shared HTTPS transport."""
import io
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wr import ai_api


def event(kind, **args):
    payload = json.dumps(dict(type=kind, **args), ensure_ascii=False)
    return f'event: {kind}\r\ndata: {payload}\r\n\r\n'.encode()


class Response(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.status = status


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.https = self.enterContext(patch.object(ai_api.http.client, 'HTTPSConnection'))
        self.vault = self.enterContext(patch.object(ai_api, 'ai_vault'))
        self.ref = '1' * 32
        self.vault.read.side_effect = lambda name: {
            'registration_id': self.ref,
            'key': 'sk-ant-api03-example' if name == 'anthropic' else 'sk-proj-example'}
        self.requests = self.https.return_value.request
        self.response = self.https.return_value.getresponse
        self.sent = []
        self.stages = []

    def test_registration_only_saves_validated_key(self):
        choices = {'data': [{'id': 'text-embedding-3'}, {'id': 'gpt-image-1'}, {'id': 'gpt-4o-audio-preview'},
                            {'id': 'gpt-5'}, {'id': 'gpt-5-mini'}, {'id': 'gpt-5-mini'}, {'id': 'bad\nkey'}],
                   'has_more': True, 'last_id': 'gpt-5-mini'}
        self.response.side_effect = [Response(choices), Response({'data': [{'id': 'o4-mini'}]})]
        ref, items = ai_api.openai.register(' sk-proj-fake ', self.stop)
        self.assertEqual([k for k, _ in items], ['gpt-5-mini', 'o4-mini', 'gpt-5'])
        self.assertRegex(ref, r'^[0-9a-f]{32}$')
        self.vault.write.assert_called_once_with('openai', {'key': 'sk-proj-fake', 'registration_id': ref})
        self.vault.read.assert_not_called()
        self.assertEqual(self.https.call_args.args[0], 'api.openai.com')
        self.assertEqual(self.requests.call_args.args, ('GET', '/v1/models?after=gpt-5-mini'))
        for call in self.requests.call_args_list:
            self.assertIsNone(call.kwargs['body'])
            self.assertEqual(call.kwargs['headers']['Authorization'], 'Bearer sk-proj-fake')

    def test_missing_replaced_or_legacy_key_never_sends_a_request(self):
        self.vault.read.side_effect = None
        for provider, key in [(ai_api.openai, 'sk-proj-other'), (ai_api.anthropic, 'sk-ant-api03-other')]:
            for record in [None, {'key': key}, {'key': key, 'registration_id': ''},
                           {'key': key, 'registration_id': '2' * 32}]:
                self.vault.read.return_value = record
                with self.assertRaises(ai_api.ApiError) as error:
                    provider.run('report and history', self.sent.append, self.stop, account=self.ref)
                self.assertNotIn(key, str(error.exception))
                with self.assertRaises(ai_api.ApiError):
                    provider.list_models(self.stop, account=self.ref)
        self.vault.write.assert_not_called()
        self.https.assert_not_called()

    def test_prevent_wrong_key_origin_and_header_injection(self):
        for key in ('sk-ant-api03-example', 'sk-a\r\nX-fake:credential', 'sk-한글', ''):
            with self.assertRaises(ai_api.ApiError):
                ai_api.openai.register(key, self.stop)
        for key in ('sk-proj-fake', 'sk-ant-oat01-fake'):
            with self.assertRaises(ai_api.ApiError):
                ai_api.anthropic.register(key, self.stop)
        self.https.assert_not_called()
        self.vault.write.assert_not_called()

    def test_registration_failure_does_not_overwrite_current_key_or_show_error_body(self):
        self.response.side_effect = [
            Response({'error': {'message': 'sk-proj-private', 'code': 'private'}}, status=401),
            Response({'data': [{'id': 'gpt-image-1'}]}), Response(b'private'),
            Response({'data': [], 'has_more': True, 'last_id': 'repeat'}),
            Response({'data': [], 'has_more': True, 'last_id': 'repeat'}),
        ]
        for _ in range(4):
            with self.assertRaises(ai_api.ApiError) as error:
                ai_api.openai.register('sk-proj-private', self.stop)
            self.assertNotIn('private', str(error.exception))
            self.assertEqual(error.exception.code, '')
        self.vault.write.assert_not_called()

    def test_openai_stream_response_and_explicit_selection(self):
        prompt = '테스트용 문장'
        self.response.side_effect = [
            Response({'data': [{'id': 'gpt-5-mini'}, {'id': 'gpt-5'}]}),
            Response(b': keepalive\n\n'
                     + event('response.reasoning_summary_text.delta', delta='private')
                     + event('response.output_text.delta', delta='문장')
                     + event('response.output_text.delta', delta=' 교정')
                     + event('response.output_text.done', text='문장 교정')
                     + event('response.completed', response={'status': 'completed', 'output': [
                         {'type': 'message', 'role': 'assistant', 'content': [
                             {'type': 'output_text', 'text': '문장 교정.'}]}]})),
        ]
        result = ai_api.openai.run(prompt, self.sent.append, self.stop, model='gpt-5', account=self.ref,
                                   on_status=self.stages.append)
        self.vault.read.assert_called_once_with('openai')
        self.assertEqual(result, '문장 교정.')
        self.assertEqual(self.sent, ['문장', ' 교정', '.'])
        self.assertIn('응답 대기 중', self.stages)
        self.assertEqual(self.requests.call_args.args, ('POST', '/v1/responses'))
        self.assertEqual(json.loads(self.requests.call_args.kwargs['body']),
                         {'model': 'gpt-5', 'stream': True, 'store': False, 'input': prompt})
        self.assertNotIn('sk-', str(self.stages))

    def test_anthropic_catalog_and_stream(self):
        prompt = '테스트'
        models = {'data': [{'id': 'claude-opus-5', 'display_name': 'Opus'},
                           {'id': 'claude-haiku-4', 'display_name': 'Haiku'}]}
        stream = (event('message_start') + event('ping')
                  + event('content_block_delta', delta={'type': 'thinking_delta', 'thinking': 'private'})
                  + event('content_block_start', content_block={'type': 'text', 'text': '테'})
                  + event('content_block_delta', delta={'type': 'text_delta', 'text': '스트'})
                  + event('message_delta', delta={'stop_reason': 'end_turn'}) + event('message_stop'))
        self.response.side_effect = [
            Response({'data': [], 'has_more': True, 'last_id': 'x'}), Response(models),
            Response(models), Response(stream)]
        items = ai_api.anthropic.list_models(self.stop, account=self.ref, on_auth=self.stages.append)
        self.assertEqual(self.stages, ['Anthropic API 키'])
        self.assertEqual(items, [('claude-haiku-4', 'Haiku'), ('claude-opus-5', 'Opus')])
        self.assertEqual(self.requests.call_args.args, ('GET', '/v1/models?after_id=x'))
        result = ai_api.anthropic.run(prompt, self.sent.append, self.stop, account=self.ref)
        self.assertEqual(result, '테스트')
        self.assertEqual(self.sent, ['테', '스트'])
        self.assertEqual(self.https.call_args.args[0], 'api.anthropic.com')
        self.assertEqual(self.requests.call_args.args, ('POST', '/v1/messages'))
        headers = self.requests.call_args.kwargs['headers']
        self.assertIn('anthropic-version', headers)
        self.assertEqual(headers['x-api-key'], 'sk-ant-api03-example')
        self.assertNotIn('Authorization', headers)
        data = json.loads(self.requests.call_args.kwargs['body'])
        self.assertEqual(data['model'], 'claude-haiku-4')
        self.assertEqual(data['messages'], [{'role': 'user', 'content': prompt}])
        self.assertTrue(data['stream'])

    def test_explicit_missing_model_never_posts_report(self):
        for provider, model in [(ai_api.openai, 'gpt-5-mini'), (ai_api.anthropic, 'claude-sonnet')]:
            self.response.return_value = Response({'data': [{'id': model}]})
            with self.assertRaisesRegex(ai_api.ApiError, '모델'):
                provider.run('private', self.sent.append, self.stop, account=self.ref, model='stale')
        self.assertEqual(self.requests.call_count, 2)
        self.assertNotIn('private', str(self.requests.call_args_list))

    def test_partial_or_failed_stream_never_accepted(self):
        for provider, model, section, ending in [
                (ai_api.openai, 'gpt-5', event('response.output_text.delta', delta='partial'),
                 [b'', b'data: [DONE]\n\n', event('response.failed'), event('response.incomplete')]),
                (ai_api.anthropic, 'claude-sonnet', event('content_block_delta', delta={
                    'type': 'text_delta', 'text': 'partial'}), [b'', event('message_stop'),
                    event('message_delta', delta={'stop_reason': 'max_tokens'}) + event('message_stop'),
                    event('error', error={'message': 'private', 'type': 'private'})])]:
            for end in ending:
                self.response.side_effect = [Response({'data': [{'id': model}]}), Response(section + end)]
                with self.assertRaises(ai_api.ApiError) as caught:
                    provider.run('test', self.sent.append, self.stop, account=self.ref)
                self.assertNotIn('private', str(caught.exception))

    def test_oauth_form_and_whitelisted_codes(self):
        url = 'https://auth.openai.com/api/accounts/oauth/token'
        form = b'grant_type=refresh_token&refresh_token=private'
        headers = {'Content-Type': 'application/x-www-form-urlencoded'}
        self.response.side_effect = [
            Response(b''), Response({'error': 'invalid_grant', 'error_description': 'private'}, 400),
            Response({'error': {'code': 'subscription_sharing_user_not_eligible'}}, 403),
            Response({'error': 'private'}, 400)]
        self.assertEqual(ai_api.request_json(url, headers, self.stop, data=form), {})
        self.assertEqual(self.requests.call_args.kwargs['body'], form)
        self.assertEqual(self.requests.call_args.kwargs['headers']['Content-Type'], headers['Content-Type'])
        for status, code in [(400, 'invalid_grant'), (403, 'subscription_sharing_user_not_eligible'), (400, '')]:
            with self.assertRaises(ai_api.ApiError) as caught:
                ai_api.request_json(url, headers, self.stop, data=form)
            self.assertEqual((caught.exception.status, caught.exception.code), (status, code))
            self.assertNotIn('private', str(caught.exception))

    def test_origins_redirects_and_size_limits(self):
        for url in ['http://api.openai.com', 'https://api.openai.com.example', 'https://api.openai.com@evil',
                    'https://other.example', 'https://auth.openai.com:1234']:
            with self.assertRaises(ai_api.ApiError):
                ai_api.request_json(url, {}, self.stop)
        self.https.assert_not_called()
        self.response.side_effect = [Response(b'private', 307), Response(b'{}' + b' ' * ai_api._LIMIT)]
        for _ in range(2):
            with self.assertRaises(ai_api.ApiError):
                ai_api.request_json('https://auth.openai.com/token', {}, self.stop)
        self.assertEqual(self.https.call_count, 2)

    def test_cancel_before_send_and_while_reading(self):
        self.stop.set()
        with self.assertRaisesRegex(ai_api.ApiError, '중지'):
            ai_api.openai.run('test', self.sent.append, self.stop, account=self.ref)
        self.https.assert_not_called()
        self.stop.clear()
        released = threading.Event()
        self.https.return_value.sock.shutdown.side_effect = lambda *_: released.set()
        def blocked():
            self.stop.set()
            released.wait(2)
            return Response({})
        self.response.side_effect = blocked
        started = time.monotonic()
        with self.assertRaisesRegex(ai_api.ApiError, '중지'):
            ai_api.openai.register('sk-proj-example', self.stop)
        self.assertTrue(released.is_set())
        self.assertLess(time.monotonic() - started, 1)
        self.vault.write.assert_not_called()

    def test_cancel_during_connect_never_posts(self):
        entered, released, finished = threading.Event(), threading.Event(), threading.Event()
        def hang_connect():
            entered.set()
            released.wait(2)
        self.https.return_value.connect.side_effect = hang_connect
        self.https.return_value.close.side_effect = finished.set
        try:
            with self.assertRaisesRegex(ai_api.ApiError, '초과'):
                ai_api.request_json('https://api.openai.com/foo', {}, self.stop, data={}, timeout=.12)
        finally:
            released.set()
        self.assertTrue(entered.is_set() and finished.wait(1))
        self.requests.assert_not_called()


if __name__ == '__main__':
    unittest.main()
