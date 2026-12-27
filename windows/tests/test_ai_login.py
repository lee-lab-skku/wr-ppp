"""Use only synthetic credentials and local callbacks. Never launch a browser or call an AI service."""
import base64
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wr import ai_login as login


HOST = 'urn:uuid:1c8cae34-7b72-4a2b-ae2f-f207f3de3ca7'


def encoded(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def segment(data):
    return encoded(json.dumps(data).encode())


def query(value):
    return {k: v[0] for k, v in parse_qs(value).items()}


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.signins, self.grants, self.connections = [], [], []
        self.result = {'client_id': 'oaiapp_local', 'code': 'private-code'}
        self.claims = {'iss': login.ISSUER, 'aud': 'oaiapp_local', 'sub': 'account',
                       'exp': int(time.time()) + 120, 'email': 'local@example.invalid'}
        self.header = {'alg': 'RS256', 'kid': 'key'}
        self.jwk = {'kty': 'RSA', 'kid': 'key', 'alg': 'RS256', 'use': 'sig'}
        self.tokens = dict(token_type='Bearer', expires_in=3600, access_token='private-access',
                           refresh_token='private-refresh', scope=login._SCOPES)
        self.previous = dict(client_id='oaiapp_local', subject='account', issuer=login.ISSUER)
        self.browser = self.enterContext(patch.object(os, 'startfile', side_effect=self.browser_open, create=True))
        self.api = self.enterContext(patch.object(login.ai_api, 'request_json', side_effect=self.respond))
        self.verify = self.enterContext(patch.object(login, '_verify_rs256', return_value=True))

    def callback(self, values, *, host=None, extra=''):
        target = urlsplit(self.signins[-1]['redirect_uri'])
        connection = http.client.HTTPConnection('127.0.0.1', target.port, timeout=2)
        self.addCleanup(connection.close)
        connection.request('GET', target.path + '?' + urlencode(values) + extra,
                           headers={'Host': host or target.netloc})
        self.connections.append(connection)

    def browser_open(self, url):
        self.signins.append(query(urlsplit(url).query))
        self.callback({'state': self.signins[-1]['state'], **self.result})

    def respond(self, url, headers, stop, *, data=None):
        if url.endswith('/.well-known/jwks.json'):
            return {'keys': [self.jwk]}
        self.grants.append(query(data.decode()))
        body = {'nonce': self.signins[-1]['nonce'], **self.claims}
        token = '.'.join([segment(self.header), segment(body), encoded(b'fake-signature')])
        return dict(id_token=token, **self.tokens)

    def test_first_registration_binds_listener_pkce_and_tokens(self):
        status = []
        result = login.authenticate(HOST, None, self.stop, on_status=status.append)
        url = urlsplit(self.browser.call_args.args[0])
        self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'auth.openai.com', '/api/accounts/authorize'))
        auth, grant = self.signins[0], self.grants[0]
        self.assertEqual(auth['client_id'], 'dynamic_agent_client')
        self.assertEqual(auth['ext_agent_host_id'], HOST)
        self.assertEqual(auth['agent_name_hint'], 'Weekly Report')
        self.assertNotIn('prompt', auth)
        self.assertEqual(auth['code_challenge_method'], 'S256')
        self.assertEqual(auth['code_challenge'], encoded(hashlib.sha256(grant['code_verifier'].encode()).digest()))
        self.assertNotIn('code_verifier', auth)
        self.assertNotEqual(auth['nonce'], auth['state'])
        self.assertRegex(auth['redirect_uri'], r'^http://127\.0\.0\.1:\d+/auth/callback$')
        self.assertEqual(grant['redirect_uri'], auth['redirect_uri'])
        self.assertEqual(grant['client_id'], 'oaiapp_local')
        self.assertEqual(grant['code'], 'private-code')
        self.assertEqual(grant['resource'], 'https://api.openai.com/v1')
        self.assertNotIn('client_secret', grant)
        self.assertEqual(result['client_id'], 'oaiapp_local')
        self.assertEqual(result['subject'], 'account')
        self.assertEqual(result['access_token'], 'private-access')
        self.assertEqual(result['scopes'], login._SCOPES.split())
        self.assertGreater(result['expires_at'], time.time())
        self.assertNotIn('private-', str(status))
        self.assertEqual([call.args[0] for call in self.api.call_args_list],
                         [login.ISSUER + '/api/accounts/oauth/token', login.ISSUER + '/.well-known/jwks.json'])
        self.verify.assert_called_once()
        response = self.connections[0].getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertNotIn(b'private-code', response.read())

    def test_reauthorization_reuses_client_without_requiring_an_id_hint(self):
        self.result.pop('client_id')
        previous = self.previous.copy()
        result = login.authenticate(HOST, previous, self.stop)
        self.assertEqual(previous, self.previous)
        self.assertEqual(result['client_id'], previous['client_id'])
        self.assertEqual(self.signins[0]['client_id'], previous['client_id'])
        self.assertFalse({'prompt', 'id_token_hint', 'agent_name_hint'} & self.signins[0].keys())
        result.update(scopes=['openid', 'email'])
        self.result['scope'] = login._SCOPES
        self.tokens.update(scope='openid email')
        disabled = login.authenticate(HOST, result, self.stop)
        self.assertEqual(self.signins[1]['prompt'], 'consent')
        self.assertEqual(self.signins[1]['id_token_hint'], result['id_token'])
        self.assertNotIn('private-access', self.browser.call_args.args[0])
        self.assertEqual(disabled['scopes'], ['openid', 'email'])

    def test_ignore_foreign_and_ambiguous_requests_without_logging(self):
        def open_url(url):
            auth = query(urlsplit(url).query)
            self.signins.append(auth)
            values = dict(self.result, state=auth['state'])
            self.callback(values, host='wrong.invalid')
            self.callback(dict(values, state='incorrect'))
            self.callback(values, extra='&state=also-wrong')
            self.callback(values)
        self.browser.side_effect = open_url
        with patch.object(sys, 'stderr', new_callable=io.StringIO) as stderr:
            login.authenticate(HOST, None, self.stop)
            self.assertEqual(stderr.getvalue(), '')
        self.assertEqual([c.getresponse().status for c in self.connections], [400, 400, 400, 200])
        self.assertEqual(len(self.grants), 1)

    def test_refuse_missing_or_mismatched_client_id_and_denied_request(self):
        for previous, result in [(None, {}), (None, {'client_id': login._REGISTER}),
                                 (self.previous, {'client_id': 'foreign'}),
                                 (None, {'error': 'access_denied', 'error_description': 'private'}),
                                 (None, {'client_id': 'local', 'iss': 'https://wrong.invalid'})]:
            self.result = dict(code='private-code', **result)
            with self.assertRaises(RuntimeError) as exc:
                login.authenticate(HOST, previous, self.stop)
            self.assertNotIn('private', str(exc.exception))
        self.api.assert_not_called()

    def test_expired_code_starts_fresh_attempt_with_issued_client_id(self):
        def first_expired(url, headers, stop, *, data=None):
            if not self.grants:
                self.grants.append(query(data.decode()))
                self.result = {'code': 'fresh-code'}
                raise login.ai_api.ApiError('private', 400, 'invalid_grant')
            return self.respond(url, headers, stop, data=data)
        self.api.side_effect = first_expired
        login.authenticate(HOST, None, self.stop)
        self.assertEqual([a['client_id'] for a in self.signins], ['dynamic_agent_client', 'oaiapp_local'])
        self.assertEqual([g['code'] for g in self.grants], ['private-code', 'fresh-code'])
        for key in ('state', 'nonce', 'code_challenge'):
            self.assertNotEqual(self.signins[0][key], self.signins[1][key])

    def test_invalid_signatures_claims_and_registration_never_replace_saved_account(self):
        for claims in [dict(iss='untrusted'), dict(exp=0), dict(sub='other'), dict(nonce='foreign'),
                       dict(aud='different'), dict(azp='other'), dict(aud=['oaiapp_local', 'other'])]:
            with self.subTest(claims=claims), patch.dict(self.claims, claims), self.assertRaises(RuntimeError):
                login.authenticate(HOST, self.previous, self.stop)
        with patch.dict(self.header, alg='none'), self.assertRaises(RuntimeError):
            login.authenticate(HOST, self.previous, self.stop)
        self.verify.return_value = False
        with self.assertRaises(RuntimeError):
            login.authenticate(HOST, self.previous, self.stop)

    def test_cancel_timeout_launcher_and_transport_failure(self):
        self.stop.set()
        with self.assertRaisesRegex(RuntimeError, '취소'):
            login.authenticate(HOST, None, self.stop)
        self.browser.assert_not_called()
        self.stop.clear()
        self.browser.side_effect = lambda url: self.stop.set()
        with self.assertRaisesRegex(RuntimeError, '취소'):
            login.authenticate(HOST, None, self.stop)
        self.stop.clear()
        self.browser.side_effect = None
        with patch.object(login, '_TIMEOUT', 0), self.assertRaisesRegex(RuntimeError, '초과'):
            login.authenticate(HOST, None, self.stop)
        self.browser.side_effect = OSError('private-url')
        with self.assertRaisesRegex(RuntimeError, '브라우저') as exc:
            login.authenticate(HOST, None, self.stop)
        self.assertNotIn('private-url', str(exc.exception))
        self.api.assert_not_called()
        self.browser.side_effect = self.browser_open
        self.api.side_effect = login.ai_api.ApiError('private-token')
        with self.assertRaises(RuntimeError) as exc:
            login.authenticate(HOST, None, self.stop)
        self.assertNotIn('private-token', str(exc.exception))


@unittest.skipUnless(os.name == 'nt', 'Windows CNG')
class SignatureTests(unittest.TestCase):
    def test_synthetic_signature_uses_the_native_rsa_provider(self):
        import clr
        clr.AddReference('System.Core')
        from System import Array, Byte
        from System.Security.Cryptography import HashAlgorithmName, RSACng, RSASignaturePadding
        signing_input = b'test.header'
        key = RSACng(2048)
        try:
            public = key.ExportParameters(False)
            signature = key.SignData(Array[Byte](signing_input), HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1)
        finally:
            key.Dispose()
        jwk = {'n': encoded(bytes(public.Modulus)), 'e': encoded(bytes(public.Exponent))}
        self.assertTrue(login._verify_rs256(jwk, signing_input, bytes(signature)))
        self.assertFalse(login._verify_rs256(jwk, signing_input + b'x', bytes(signature)))


if __name__ == '__main__':
    unittest.main()
