"""Session and request boundaries with synthetic accounts and offline responses."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wr import ai_api, ai_chatgpt as chat, ai_login, ai_vault


NOW = 1_800_000_000
AUTH = 'https://auth.openai.com'
API = 'https://api.openai.com/v1'
SCOPE = 'chatgpt.tokens.use.direct'
MODELS = {'models': [
    {'slug': 'quick', 'display_name': 'Quick', 'visibility': 'list'},
    {'slug': 'hidden', 'visibility': 'hide'},
    {'slug': 'image', 'visibility': 'list', 'input_modalities': ['image']},
    {'slug': 'other', 'visibility': 'list', 'input_modalities': ['text', 'image']},
]}
ROTATED = {'access_token': 'next-access', 'refresh_token': 'next-refresh', 'expires_in': 3600}
DISCOVERY = {'issuer': AUTH, 'revocation_endpoint': AUTH + '/oauth/revoke'}


def record(user='first', **options):
    return dict({'issuer': AUTH, 'subject': user, 'email': user + '@example.invalid',
                 'client_id': 'client-' + user, 'access_token': 'access-' + user,
                 'refresh_token': 'refresh-' + user, 'id_token': 'identity-' + user, 'expires_at': NOW + 3600,
                 'scopes': ['openid', SCOPE]}, **options)


class ChatGPTTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.saved = {}
        self.enterContext(patch.object(ai_vault, 'root', return_value=Path(directory)))
        self.enterContext(patch.object(ai_vault, 'read', side_effect=lambda k: deepcopy(self.saved.get(k))))
        self.enterContext(patch.object(ai_vault, 'write',
                                       side_effect=lambda k, v: self.saved.update({k: deepcopy(v)})))
        self.enterContext(patch.object(ai_vault, 'delete', side_effect=lambda k: self.saved.pop(k, None)))
        self.enterContext(patch.object(chat, 'time', SimpleNamespace(time=lambda: NOW)))
        self.browser = self.enterContext(patch.object(ai_login, 'authenticate'))
        self.network = self.enterContext(patch.object(ai_api, 'request_json', return_value=MODELS))
        self.stream = self.enterContext(patch.object(ai_api, 'stream_responses'))

    def login(self, user='first', ref='', **options):
        self.browser.return_value = record(user, **options)
        return chat.login(ref, self.stop)

    def stored(self, account):
        return self.saved['chatgpt']['accounts'][account.ref]

    def test_consent_then_reauthorize_same_registration_and_welcome_only_once(self):
        self.assertEqual(chat.accounts(), ('', []))
        self.assertFalse(chat.detect())
        with self.assertRaisesRegex(RuntimeError, '로그인'):
            chat.list_models(self.stop)
        account, welcome = self.login(scopes=['openid', 'email'])
        self.assertEqual(account.state, 'consent')
        self.assertFalse(welcome)
        self.assertFalse(chat.detect())
        with self.assertRaisesRegex(RuntimeError, '권한'):
            chat.run('test', None, self.stop)
        self.network.assert_not_called()
        self.stream.assert_not_called()
        host = self.browser.call_args.args[0]
        self.assertEqual(host, self.saved['chatgpt_host']['id'])
        previous = deepcopy(self.stored(account))
        active, welcome = self.login(ref=account.ref)
        self.browser.assert_called_with(host, previous, self.stop, on_status=None)
        self.assertEqual(active.ref, account.ref)
        self.assertEqual(active.state, 'ready')
        self.assertTrue(welcome)
        self.assertTrue(chat.detect())
        self.assertEqual(self.login(ref=account.ref), (active, False))
        self.assertEqual(chat.accounts(), (active.ref, [active]))

    def test_switching_users_does_not_send_stale_requests_or_expose_tokens(self):
        first, _ = self.login()
        second, _ = self.login('second')
        self.assertEqual(chat.accounts(), (second.ref, [first, second]))
        self.assertNotIn('access-', repr(chat.accounts()))
        self.assertNotIn('refresh-', repr(chat.accounts()))
        with self.assertRaisesRegex(RuntimeError, '변경'):
            chat.run('test', None, self.stop, account=first.ref)
        with self.assertRaisesRegex(RuntimeError, '변경'):
            chat.select('missing')
        self.network.assert_not_called()
        self.stream.assert_not_called()
        chat.select(first.ref)
        self.assertEqual(chat.current(), first)
        chat.list_models(self.stop)
        self.network.assert_called_once_with(API + '/models', {'Authorization': 'Bearer access-first'}, self.stop)
        self.assertEqual(self.stored(second)['refresh_token'], 'refresh-second')

    def test_rejected_or_cancelled_login_never_replaces_the_active_account(self):
        first, _ = self.login()
        previous = deepcopy(self.saved)
        for bad in ({'issuer': 'https://example.invalid'}, {'client_id': 'wrong'}, {'subject': 'other'}):
            with self.subTest(bad=bad), self.assertRaisesRegex(RuntimeError, '변경'):
                self.login(ref=first.ref, **bad)
        with self.assertRaisesRegex(RuntimeError, '변경'):
            self.login('other', client_id='client-first')
        self.browser.side_effect = RuntimeError('사용자 거절')
        with self.assertRaisesRegex(RuntimeError, '거절'):
            self.login('second')

        def cancelled(host, previous, stop, *, on_status):
            on_status('브라우저 승인')
            stop.set()
            return record('second')
        stages = []
        self.browser.side_effect = cancelled
        with self.assertRaisesRegex(RuntimeError, '취소'):
            chat.login('', self.stop, on_status=stages.append)
        self.assertEqual(stages, ['브라우저 승인'])
        self.assertEqual(self.saved, previous)

    def test_late_browser_callback_cannot_restore_a_revoked_registration(self):
        first, _ = self.login()

        def delayed(host, previous, stop, **kwargs):
            self.network.side_effect = [DISCOVERY, {}]
            self.assertTrue(chat.logout(first.ref, stop))
            return record(access_token='late-access')

        self.browser.side_effect = delayed
        with self.assertRaisesRegex(RuntimeError, '변경'):
            chat.login(first.ref, self.stop)
        self.assertEqual(chat.current().state, 'signed_out')
        self.assertNotIn('late-access', repr(self.saved))

    def test_logout_revokes_only_target_and_preserves_identity_for_sign_in(self):
        first, _ = self.login()
        second, _ = self.login('second')
        self.network.side_effect = [DISCOVERY, {}]
        self.assertTrue(chat.logout(first.ref, self.stop))
        discovery, revoke = self.network.call_args_list
        self.assertEqual(discovery.args, (AUTH + '/.well-known/openid-configuration', {}, self.stop))
        self.assertEqual(revoke.args[0], DISCOVERY['revocation_endpoint'])
        self.assertEqual(parse_qs(revoke.kwargs['data'].decode()), {
            'client_id': ['client-first'], 'token': ['refresh-first'], 'token_type_hint': ['refresh_token']})
        self.assertEqual(chat.current(), second)
        chat.select(first.ref)
        self.assertEqual(chat.current().state, 'signed_out')
        self.assertFalse(chat.detect())
        self.assertFalse({'access_token', 'refresh_token', 'id_token', 'scopes'} & self.stored(first).keys())
        self.assertTrue(chat.logout(first.ref, self.stop))
        self.assertEqual(self.network.call_count, 2)
        previous = deepcopy(self.stored(first))
        self.assertEqual(self.login(ref=first.ref), (first, False))
        self.assertEqual(self.browser.call_args.args[1], previous)
        self.assertEqual(self.stored(second)['access_token'], 'access-second')

    def test_bad_revocation_metadata_never_receives_refresh_token(self):
        for metadata in [dict(DISCOVERY, issuer='https://example.invalid'),
                         dict(DISCOVERY, revocation_endpoint='https://auth.openai.com.example.invalid/revoke'),
                         dict(DISCOVERY, revocation_endpoint='http://auth.openai.com/revoke')]:
            account, _ = self.login()
            self.network.reset_mock()
            self.network.return_value = metadata
            self.assertFalse(chat.logout(account.ref, self.stop))
            self.assertEqual(self.network.call_count, 1)
            self.assertNotIn('refresh-first', repr(self.network.call_args))
            self.assertEqual(chat.current().state, 'signed_out')

    def test_revocation_failure_clears_local_tokens_and_retries_only_transient_errors(self):
        for status, attempts in [(403, 1), (503, 2)]:
            user, _ = self.login()
            self.network.reset_mock()
            self.network.side_effect = [DISCOVERY, ai_api.ApiError('failed', status)] * attempts
            with patch.object(self.stop, 'wait', return_value=False):
                self.assertFalse(chat.logout(user.ref, self.stop))
            self.assertEqual(self.network.call_count, 2 * attempts)
            self.assertEqual(chat.current().state, 'signed_out')
            self.assertNotIn('refresh_token', self.stored(user))

    def test_refresh_rotates_credentials_before_discovery_and_preserves_existing_scope(self):
        user, _ = self.login(expires_at=NOW + 10)
        self.network.side_effect = [ROTATED, MODELS, MODELS]
        chat.list_models(self.stop)
        chat.list_models(self.stop)
        refresh, first, second = self.network.call_args_list
        self.assertEqual(refresh.args[0], AUTH + '/api/accounts/oauth/token')
        self.assertEqual(refresh.args[1], {'Content-Type': 'application/x-www-form-urlencoded'})
        self.assertEqual(parse_qs(refresh.kwargs['data'].decode()), {
            'grant_type': ['refresh_token'], 'client_id': ['client-first'], 'refresh_token': ['refresh-first'],
            'resource': [API]})
        self.assertEqual(self.stored(user)['expires_at'], NOW + 3600)
        self.assertEqual(self.stored(user)['refresh_token'], 'next-refresh')
        self.assertIn(SCOPE, self.stored(user)['scopes'])
        for call in (first, second):
            self.assertEqual(call.args, (API + '/models', {'Authorization': 'Bearer next-access'}, self.stop))

    def test_cancel_during_refresh_saves_replacement_but_sends_no_prompt(self):
        user, _ = self.login(expires_at=NOW - 1)

        def refresh(url, headers, stop, **kwargs):
            self.stop.set()
            self.assertFalse(stop.is_set())
            return ROTATED
        self.network.side_effect = refresh
        with self.assertRaisesRegex(RuntimeError, '취소'):
            chat.run('test', None, self.stop)
        self.assertEqual(self.stored(user)['refresh_token'], 'next-refresh')
        self.assertEqual(self.network.call_count, 1)
        self.stream.assert_not_called()

    def test_refresh_earliest_time_respected_and_lost_scope_stops_transmission(self):
        user, _ = self.login(expires_at=NOW + 60, earliest_refresh_at=NOW + 20)
        chat.list_models(self.stop)
        self.network.assert_called_once_with(API + '/models', {'Authorization': 'Bearer access-first'}, self.stop)
        self.stored(user)['earliest_refresh_at'] = NOW
        self.network.return_value = dict(ROTATED, scope='openid email')
        with self.assertRaisesRegex(RuntimeError, '권한'):
            chat.run('private prompt', None, self.stop)
        self.assertEqual(chat.current().state, 'consent')
        self.assertEqual(self.stored(user)['refresh_token'], 'next-refresh')
        self.assertEqual(self.network.call_count, 2)
        self.stream.assert_not_called()

    def test_terminal_refresh_error_clears_only_expired_session(self):
        other, _ = self.login('other')
        for code in ['invalid_grant', 'refresh_token_reused', 'refresh_token_expired', 'invalid_refresh_token']:
            user, _ = self.login(expires_at=NOW)
            self.network.side_effect = ai_api.ApiError('private diagnostic', 400, code)
            with self.subTest(code=code), self.assertRaisesRegex(RuntimeError, '로그인'):
                chat.list_models(self.stop)
            self.assertEqual(chat.current().state, 'signed_out')
            self.assertNotIn('refresh_token', self.stored(user))
            self.assertEqual(self.stored(other)['access_token'], 'access-other')

    def test_transient_error_and_malformed_token_never_replace_stored_credentials(self):
        self.login(expires_at=NOW)
        previous = deepcopy(self.saved)
        for result in [ai_api.ApiError('private diagnostic', 503), {}, dict(ROTATED, expires_in=-1),
                       dict(ROTATED, token_type='unknown'), dict(ROTATED, refresh_token='')]:
            self.network.side_effect = [result]
            with self.assertRaises(RuntimeError) as error:
                chat.list_models(self.stop)
            self.assertNotIn('private diagnostic', str(error.exception))
            self.assertEqual(self.saved, previous)

    def test_discovery_and_streaming_with_default_and_explicit_model(self):
        user, _ = self.login()
        sources = []
        self.assertEqual(chat.list_models(self.stop, on_auth=sources.append), [('quick', 'Quick'), ('other', 'other')])
        self.assertEqual(sources, ['ChatGPT 플랜 사용 중'])
        self.stream.assert_not_called()

        def respond(url, headers, body, emit, stop):
            emit('수정')
            emit(' 완료')
            return '수정 완료'
        self.stream.side_effect = respond
        for model, expected, title in [('', 'quick', 'Quick'), ('other', 'other', 'other')]:
            output, stages = [], []
            answer = chat.run('한 문장', output.append, self.stop, model=model, on_status=stages.append,
                              account=user.ref)
            self.assertEqual(answer, '수정 완료')
            self.assertEqual(output, ['수정', ' 완료'])
            self.assertEqual(stages, ['ChatGPT 계정 확인 중', '모델 확인 중', title + ' · 응답 준비 중'])
            self.stream.assert_called_with(API + '/responses', {'Authorization': 'Bearer access-first'},
                {'model': expected, 'input': [{'role': 'user', 'content': '한 문장'}], 'store': False, 'stream': True},
                output.append, self.stop)
        self.assertEqual(self.network.call_count, 3)
        self.assertNotIn('한 문장', repr(self.network.call_args_list))
        self.assertNotIn('한 문장', repr(self.saved))

    def test_unknown_hidden_empty_or_cancelled_catalog_never_sends_prompt(self):
        self.login()
        for choice in ['unknown', 'hidden', 'image']:
            with self.assertRaisesRegex(RuntimeError, '모델'):
                chat.run('test', None, self.stop, model=choice)
        self.network.return_value = {'models': []}
        with self.assertRaisesRegex(RuntimeError, '모델'):
            chat.run('test', None, self.stop)
        self.network.side_effect = lambda *args: self.stop.set() or MODELS
        with self.assertRaisesRegex(RuntimeError, '취소'):
            chat.run('test', None, self.stop)
        self.stream.assert_not_called()

    def test_api_errors_hide_raw_diagnostics(self):
        self.login()
        for status, message in [(401, '인증'), (403, '권한'), (429, '한도'), (500, '다시'), (0, '네트워크')]:
            error = ai_api.ApiError('private diagnostic', status)
            self.network.side_effect = error
            with self.assertRaisesRegex(RuntimeError, message) as caught:
                chat.list_models(self.stop)
            self.assertNotIn('private diagnostic', str(caught.exception))
            self.network.side_effect = None
            self.stream.side_effect = error
            with self.assertRaisesRegex(RuntimeError, message) as caught:
                chat.run('test', None, self.stop)
            self.assertNotIn('private diagnostic', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
