"""Account dialog, native writing panel and Windows vault, with offline identities."""
import gc
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'windows'), str(ROOT)]


@unittest.skipUnless(os.name == 'nt', 'Windows native UI and DPAPI')
class AccountPanelTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from wr import ai_api, ai_chatgpt, ai_login, ai_vault, core
        from wr.gui import App

        # Finalize any earlier Tk application on its owning thread before
        # the next test starts the token and catalog workers.
        gc.collect()
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.temp / 'settings.json'
        self.enterContext(patch.dict(os.environ, WR_CONFIG=str(self.config), LOCALAPPDATA=str(self.temp)))
        self.enterContext(patch.object(core, 'STATE_ROOT', self.temp))
        self.vault, self.chat = ai_vault, ai_chatgpt
        self.login = self.enterContext(patch.object(ai_login, 'authenticate'))
        self.network = self.enterContext(patch.object(ai_api, 'request_json', side_effect=self.respond))
        self.stream = self.enterContext(patch.object(ai_api, 'stream_responses'))
        self.info = self.enterContext(patch('wr.ai_accounts.messagebox.showinfo'))
        self.confirm = self.enterContext(patch('wr.ai_accounts.messagebox.askyesno', return_value=True))
        self.errors = []
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception = lambda typ, exc, tb: self.errors.append(exc)
        self.addCleanup(self.root.destroy)
        self.app = App(self.root)
        self.ui = self.app.ai
        self.app.toggle_ai(True)
        self.root.update()
        self.assertEqual(self.ui.provider.get(), 'ChatGPT')
        self.network.assert_not_called()

    def respond(self, url, headers, stop, **kw):
        if url.endswith('openid-configuration'):
            return {'issuer': 'https://auth.openai.com', 'revocation_endpoint': 'https://auth.openai.com/revoke'}
        if url.endswith('revoke'):
            return {}
        if url.endswith('/models'):
            if 'anthropic' in url:
                return {'data': [{'id': 'claude-example', 'display_name': 'Example'}]}
            if headers['Authorization'].startswith('Bearer sk-'):
                return {'data': [{'id': 'gpt-5-mini'}]}
            return {'models': [dict(visibility='list', slug=name, display_name=name)
                               for name in ('demo-1', 'demo-2')]}
        raise AssertionError('unexpected request')

    def wait(self, dialog=None):
        deadline = time.monotonic() + 6
        while (dialog and dialog.stop) or self.ui.discovery or self.ui.cancel:
            self.root.update()
            if self.errors:
                raise self.errors[0]
            self.assertLess(time.monotonic(), deadline, self.app.status.get())
            time.sleep(.01)
        self.root.update()
        self.assertFalse(self.errors)

    @staticmethod
    def account(user, approved=True):
        return dict(issuer='https://auth.openai.com', subject=user, email=user + '@example.invalid',
                    client_id='registration-' + user, access_token='private-access-' + user,
                    refresh_token='private-renew', id_token='private-identity', expires_at=time.time() + 3600,
                    scopes=['chatgpt.tokens.use.direct'] if approved else ['openid'])

    def direct_signin(self, approved=True):
        self.login.return_value = self.account('first', approved)
        self.ui.plan_link.invoke()
        from wr.ai_accounts import Accounts
        win = next(child for child in self.root.winfo_children() if isinstance(child, Accounts))
        self.wait(win)
        return win

    def test_direct_connection_and_review_without_cli_or_saved_plaintext(self):
        win = self.direct_signin()
        self.info.assert_called_once()
        self.stream.assert_not_called()
        self.assertIn('demo-1', win.model.get())
        win.model.current(2)
        win.apply.invoke()
        self.wait()
        self.assertEqual(self.ui.model_box.get(), 'demo-2')
        self.assertIn('사용량', self.ui.plan_link['text'])
        self.ui.scope.set('보고서 전체')
        self.ui._content('요약 초안')
        self.stream.return_value = '요약\n<<<WR_CHANGES>>>\n{"changes":{"abstract":"검토용 초안"}}'
        self.ui.send()
        self.wait()
        args = self.stream.call_args.args
        self.assertEqual(args[2]['model'], 'demo-2')
        self.assertFalse(args[2]['store'])
        self.assertIsNotNone(self.ui.pending)
        self.assertEqual(self.app.texts['abstract'].get('1.0', 'end-1c'), '')
        self.ui.apply()
        self.assertEqual(self.app.texts['abstract'].get('1.0', 'end-1c'), '검토용 초안')
        self.app.form_file = self.temp / 'draft.wr.json'
        self.app.config['ai_save_history'] = True
        self.app.save_report()
        for path in self.temp.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'private-', path.read_bytes())
                self.assertNotIn(b'@example.invalid', path.read_bytes())
        self.assertEqual(json.loads(self.config.read_text(encoding='utf8'))['ai_provider'], 'ChatGPT')

    def test_plan_consent_and_logout_preserve_registration_without_inference(self):
        win = self.direct_signin(approved=False)
        self.assertTrue(win.apply.instate(['disabled']))
        self.network.assert_not_called()
        self.info.assert_not_called()
        ref = self.chat.current().ref
        self.login.return_value = self.account('first')
        win.login(ref)
        self.wait(win)
        self.assertTrue(self.chat.detect())
        win.logout(ref)
        self.wait(win)
        self.assertFalse(self.chat.detect())
        self.assertEqual(self.chat.current().ref, ref)
        self.assertTrue(win.apply.instate(['disabled']))
        win.close()
        self.ui._content('질문')
        self.ui.send()
        self.stream.assert_not_called()
        self.assertEqual(self.ui.composer.get('1.0', 'end-1c'), '질문')

    def test_switching_accounts_splits_context_and_retains_draft(self):
        win = self.direct_signin()
        win.choose()
        self.wait()
        self.ui._content('첫 질문')
        self.stream.return_value = '첫 계정 답변'
        self.ui.send()
        self.wait()
        self.ui.include_history.set(True)
        self.ui._content('두 번째 질문')
        self.assertIn('첫 계정 답변', self.ui.prepare()[2])
        win = self.ui.accounts()
        self.login.return_value = self.account('second')
        win.login(None)
        self.wait(win)
        self.assertEqual(len(win.users), 2)
        win.choose()
        self.wait()
        self.assertFalse(self.ui._recent())
        self.assertFalse(self.ui.include_history.get())
        self.assertNotIn('첫 계정 답변', self.ui.prepare()[2])
        self.assertIn('두 번째 질문', self.ui.prepare()[2])
        win = self.ui.accounts()
        win.user.current(0)
        win._switch(None)
        self.wait(win)
        win.close()
        self.wait()
        self.assertTrue(self.ui._recent())

    def test_key_registration_selection_and_deletion_are_separate(self):
        for name, slot, key in [('OpenAI API', 'openai', 'sk-proj-synthetic'),
                                ('Claude API', 'anthropic', 'sk-ant-api03-synthetic')]:
            win = self.ui.accounts()
            win.provider.set(name)
            win.show()
            self.assertTrue(win.key['show'])
            win.key.insert(0, key)
            win.register()
            self.wait(win)
            self.assertEqual(win.key.get(), '')
            self.assertEqual(self.vault.read(slot)['key'], key)
            self.assertNotIn(key, win.message.get())
            win.apply.invoke()
            self.wait()
            self.assertEqual(self.ui.provider.get(), name)
            self.assertNotIn(key, self.config.read_text(encoding='utf8'))
            win = self.ui.accounts()
            win.remove_key()
            self.assertFalse(self.vault.exists(slot))
            win.close()
            self.wait()
            self.assertFalse(self.ui.catalogs.get(name))
        self.stream.assert_not_called()
        self.login.assert_not_called()

    def test_api_history_survives_restart_but_not_a_key_replacement_in_another_window(self):
        from wr import ai_api, ai_panel

        name = 'OpenAI API'
        ref, _ = ai_api.openai.register('sk-proj-first', threading.Event())
        self.ui.provider.set(name)
        self.ui._provider_changed()
        self.wait()
        self.ui._content('첫 질문')
        self.stream.return_value = '첫 계정 답변'
        self.ui.send()
        self.wait()
        self.assertEqual(self.ui.history[-1]['identity'], ref)
        self.app.form_file = self.temp / 'draft.wr.json'
        self.app.config['ai_save_history'] = True
        self.app.save_report()

        # A fresh panel loads the report's saved history and the same vault.
        self.ui = ai_panel.AiPanel(self.app.panes, self.app)
        self.ui.document_changed()
        self.ui.activate()
        self.wait()
        self.assertEqual(self.ui._recent(), [('첫 질문', '첫 계정 답변')])
        self.ui.include_history.set(True)
        self.ui._content('두 번째 질문')
        self.assertIn('첫 계정 답변', self.ui.prepare()[2])

        # Another instance registers a new key while this draft is open.
        replacement, _ = ai_api.openai.register('sk-proj-second', threading.Event())
        self.assertNotEqual(ref, replacement)
        self.stream.reset_mock()
        self.network.reset_mock()
        self.ui.activate()
        self.ui.send()
        self.wait()
        self.network.assert_not_called()
        self.stream.assert_not_called()
        self.assertIn('변경', self.ui.log.get('1.0', 'end'))
        self.assertEqual(self.ui.composer.get('1.0', 'end-1c'), '두 번째 질문')
        self.confirm.return_value = False
        win = self.ui.accounts()
        self.assertTrue(win.apply.instate(['disabled']))
        self.assertEqual(self.ui.identities[name], ref)
        self.confirm.return_value = True
        win.show()
        self.wait(win)
        win.close()
        self.wait()
        self.assertEqual(self.ui.identities[name], replacement)
        self.assertFalse(self.ui._recent())
        self.assertFalse(self.ui.include_history.get())
        self.ui.send()
        self.wait()
        self.stream.assert_called_once()
        self.assertNotIn('첫 계정 답변', self.stream.call_args.args[2]['input'])
        self.assertEqual(self.ui.history[-1]['identity'], replacement)


if __name__ == '__main__':
    unittest.main()
