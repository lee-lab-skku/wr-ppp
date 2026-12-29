"""Isolated checks with synthetic credentials and the current Windows user's DPAPI."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wr import ai_vault as vault


@unittest.skipUnless(os.name == 'nt', 'Windows DPAPI')
class VaultTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.config = self.base / 'report' / 'settings.json'
        self.local = self.base / 'local'
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.local), WR_CONFIG=str(self.config)))
        self.directory = self.local / 'WeeklyReport' / 'credentials'
        self.secret = 'test-only-fake-secret-10002'

    def test_isolated_slots_roundtrip_overwrite_delete(self):
        self.assertFalse(vault.exists('chatgpt'))
        self.assertIsNone(vault.read('chatgpt'))
        self.assertFalse(self.directory.exists())
        self.assertEqual(vault.root(), self.directory)
        self.assertTrue(vault.root().is_dir())
        for name in ('chatgpt', 'chatgpt_host', 'openai', 'anthropic'):
            data = {'token': self.secret, 'owner': '모의 계정', 'nested': [name, 0, True, None]}
            vault.write(name, data)
            self.assertTrue(vault.exists(name))
            self.assertEqual(vault.read(name), data)
        files = list(self.directory.iterdir())
        self.assertEqual(len(files), 4)
        for file in files:
            self.assertNotIn(self.secret.encode(), file.read_bytes())
        self.assertFalse(self.config.parent.exists())
        vault.write('chatgpt', {'new': 'token'})
        self.assertEqual(vault.read('chatgpt'), {'new': 'token'})
        vault.delete('chatgpt')
        vault.delete('chatgpt')
        self.assertIsNone(vault.read('chatgpt'))
        self.assertEqual(vault.read('openai')['token'], self.secret)
        self.assertEqual(len(list(self.directory.iterdir())), 3)

    def test_malformed_and_swapped_records_rejected(self):
        vault.write('openai', {'key': self.secret})
        original = vault._path('openai').read_bytes()
        modified = bytearray(original)
        modified[-1] ^= 1
        path = vault._path('anthropic')
        path.write_bytes(original)
        with self.assertRaises(RuntimeError):
            vault.read('anthropic')
        path = vault._path('openai')
        for damaged in (b'', b'not encrypted', modified, original[:20], b'x' * (vault._MAX_RECORD + 1)):
            path.write_bytes(damaged)
            with self.assertRaises(RuntimeError) as raised:
                vault.read('openai')
            self.assertNotIn(self.secret, str(raised.exception))
            self.assertNotIn(str(self.directory), str(raised.exception))
        vault.delete('openai')
        self.assertFalse(vault.exists('openai'))

    def test_failed_replace_does_not_lose_old_credentials_or_leak_plaintext(self):
        vault.write('chatgpt', {'token': 'first'})
        with patch.object(os, 'replace', side_effect=PermissionError(self.secret)) as replace:
            with self.assertRaises(RuntimeError) as raised:
                vault.write('chatgpt', {'token': self.secret})
            self.assertNotIn(self.secret, str(raised.exception))
            self.assertFalse(Path(replace.call_args.args[0]).exists())
        self.assertEqual(vault.read('chatgpt'), {'token': 'first'})
        self.assertEqual(len(list(self.directory.iterdir())), 1)

    def test_unsafe_names_bad_inputs_and_invalid_profile_never_fall_back_to_checkout(self):
        for name in ('', '../unsafe', 'secret/api', 'C:/bad', 'OPENAI', None):
            with self.assertRaises(RuntimeError):
                vault.write(name, {})
        for payload in (None, ['invalid'], {'x': object()}, {'token': 'a' * vault._MAX_RECORD}):
            with self.assertRaises(RuntimeError):
                vault.write('openai', payload)
        with patch.dict(os.environ, LOCALAPPDATA='relative'):
            with self.assertRaises(RuntimeError):
                vault.write('openai', {})
        self.assertFalse(self.directory.exists())


if __name__ == '__main__':
    unittest.main()
