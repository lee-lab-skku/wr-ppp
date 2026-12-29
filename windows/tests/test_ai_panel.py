"""Offline integration through the native UI. Providers never see a real report."""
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


@unittest.skipUnless(os.name == 'nt', 'Windows native writer')
class PanelTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from wr import ai_document as doc, ai_panel, ai_writing, core
        from wr.gui import App

        self.doc, self.marker = doc, ai_writing.MARKER
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.enterContext(patch.object(core, 'STATE_ROOT', self.folder))
        self.enterContext(patch.dict(os.environ, WR_CONFIG=str(self.folder / 'config.json')))
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app = App(self.root)
        self.panel = self.app.ai
        self.app.editor_tabs.select(1)
        self.body = self.app.texts['Progress']
        self.body.insert('1.0', '앞부분 측정 중 뒷부분')
        self.app.texts['Plans'].insert('1.0', '다음 계획')
        self.body.tag_add('sel', '1.4', '1.8')
        self.root.update()
        self.providers = {}
        self.catalogs = {}
        for name, provider in ai_panel.PROVIDERS.items():
            self.enterContext(patch.object(provider, 'detect', return_value=True))
            self.providers[name] = self.enterContext(patch.object(provider, 'run'))
            self.catalogs[name] = self.enterContext(patch.object(provider, 'list_models', return_value=[
                ('one', 'One · 기본'), ('two', 'Two')] if name == 'Codex' else [('opus', 'Claude Opus')]))
        self.panel.provider.set('Codex')
        self.app.toggle_ai(True)
        self.root.update()
        self.codex = self.providers['Codex']
        self.question = '문장 다듬기'
        self.panel._content(self.question)
        self.reply = '바꿔 보세요.\n' + self.marker + '\n{"changes":{"selection":"측정하는 중"}}'

    def until(self, check):
        deadline = time.monotonic() + 4
        while not check():
            self.root.update()
            self.assertLess(time.monotonic(), deadline, self.app.status.get())
            time.sleep(.01)

    def test_model_choice_persists_per_provider_and_is_used(self):
        ui = self.panel
        self.until(lambda: not ui.discovery)
        self.assertIn('자동', ui.model_box.get())
        self.codex.assert_not_called()
        ui.model_box.current(2)
        ui._model_changed()
        ui.provider.set('Claude Code')
        ui._provider_changed()
        self.until(lambda: not ui.discovery)
        self.assertEqual(ui.model_ids, ['', 'opus'])
        ui.model_box.current(1)
        ui._model_changed()
        self.providers['Claude Code'].return_value = '응답'
        ui.send()
        self.until(lambda: not ui.cancel)
        self.assertEqual(self.providers['Claude Code'].call_args.kwargs['model'], 'opus')
        ui.provider.set('Codex')
        ui._provider_changed()
        self.assertEqual(ui.model_box.get(), 'Two')
        self.codex.return_value = '다른 응답'
        ui._content(self.question)
        ui.send()
        self.until(lambda: not ui.cancel)
        self.assertEqual(self.codex.call_args.kwargs['model'], 'two')
        config = json.loads((self.folder / 'config.json').read_text(encoding='utf8'))
        self.assertEqual(config['ai_models'], {'Codex': 'two', 'Claude Code': 'opus'})
        self.assertEqual(config['ai_provider'], 'Codex')
        self.assertNotIn(self.question, json.dumps(config, ensure_ascii=False))

    def test_cancel_old_discovery_and_recover_from_removed_model(self):
        ui = self.panel
        self.until(lambda: not ui.discovery)
        ui.model_box.current(2)
        ui._model_changed()
        interrupted = threading.Event()
        def slow(stop, **kwargs):
            if stop.wait(3):
                interrupted.set()
            return [('wrong', 'Wrong')]
        self.catalogs['Codex'].side_effect = slow
        ui._load_models(refresh=True)
        ui.provider.set('Claude Code')
        ui._provider_changed()
        self.until(lambda: interrupted.is_set() and not ui.discovery)
        self.assertEqual(ui.model_ids, ['', 'opus'])
        ui.provider.set('Codex')
        self.catalogs['Codex'].side_effect = None
        self.catalogs['Codex'].return_value = [('one', 'One')]
        ui._load_models(refresh=True)
        self.until(lambda: not ui.discovery)
        self.assertIn('사용 불가', ui.model_box.get())
        ui.send()
        self.codex.assert_not_called()
        ui.model_box.current(0)
        ui._model_changed()
        self.assertEqual(ui.model_ids, ['', 'one'])
        self.codex.return_value = '답변'
        ui.send()
        self.until(lambda: not ui.cancel)
        self.assertEqual(self.codex.call_args.kwargs['model'], '')

    def test_real_stages_timer_cancellation_and_model_load_failure(self):
        ui = self.panel
        self.until(lambda: not ui.discovery)
        self.catalogs['Codex'].side_effect = RuntimeError('로그인 필요')
        ui._load_models(refresh=True)
        self.until(lambda: not ui.discovery)
        self.assertIn('로그인', ui.connection.get())
        self.assertTrue(ui.model_box.instate(['readonly']))
        cancelled = threading.Event()
        def watch(prompt, emit, stop, *, model, on_status):
            on_status('모델 확인 중')
            if stop.wait(3):
                cancelled.set()
            return self.reply
        self.codex.side_effect = watch
        ui.send()
        self.until(lambda: ui.stage['text'] == '모델 확인 중')
        self.assertTrue(ui.activity.winfo_manager())
        self.assertTrue(ui.model_box.instate(['disabled']))
        ui.started -= 62
        self.until(lambda: ui.elapsed['text'].startswith('1:'))
        ui.send_button.invoke()
        self.until(cancelled.is_set)
        self.assertFalse(ui.activity.winfo_manager())
        self.assertTrue(ui.model_box.instate(['readonly']))
        self.assertIsNone(ui.timer)
        self.assertIsNone(ui.pending)

    def test_theme_preserves_draft_and_review_and_saves_only_preferences(self):
        from wr import via
        ui = self.panel
        self.app.settings['pdf_output'].set('아직 저장하지 않은 경로')
        self.app.dark_mode.set(True)
        self.app.change_theme()
        self.root.update()
        self.assertEqual(self.body['background'], via.SURFACE)
        self.assertEqual(ui.composer['foreground'], via.INK)
        self.assertTrue(self.app.preview.dark)
        self.assertEqual(ui.composer.get('1.0', 'end-1c'), self.question)
        config = json.loads((self.folder / 'config.json').read_text(encoding='utf8'))
        self.assertEqual(config, {'dark_mode': True})
        self.codex.return_value = self.reply
        ui.send()
        self.until(lambda: ui.pending)
        self.assertTrue(ui.model_box.instate(['disabled']))
        old = ui.log.tag_cget('old', 'background')
        for dark in [False, True, False]:
            self.app.dark_mode.set(dark)
            self.app.change_theme()
            self.root.update()
            self.assertEqual(self.app.preview.dark, dark)
            self.assertEqual(ui.log.tag_cget('old', 'background') == old, dark)
        ui.accept.invoke()
        self.assertEqual(self.body.get('1.0', 'end-1c'), '앞부분 측정하는 중 뒷부분')
        self.assertTrue(ui.model_box.instate(['readonly']))
        ui.revert()
        self.assertEqual(self.body.get('1.0', 'end-1c'), '앞부분 측정 중 뒷부분')

    def test_partial_text_proposal_accept_and_revert_never_save(self):
        done = threading.Event()
        self.addCleanup(done.set)
        def stream(prompt, emit, stop, **kwargs):
            emit('중간 응답')
            done.wait(3)
            return self.reply
        self.codex.side_effect = stream
        self.assertEqual(self.panel.scope.get(), self.doc.SELECTION)
        self.panel.send()
        self.until(lambda: '중간 응답' in self.panel.log.get('1.0', 'end'))
        self.assertEqual(self.panel.stage['text'], '답변 작성 중')
        self.assertIn('수신', self.panel.hint['text'])
        prompt = self.codex.call_args.args[0]
        self.assertIn('측정 중', prompt)
        self.assertNotIn('뒷부분', prompt)
        self.assertNotIn('다음 계획', prompt)
        done.set()
        self.until(lambda: self.panel.pending)
        log = self.panel.log.get('1.0', 'end')
        self.assertNotIn(self.marker, log)
        self.assertIn('측정하는 중', log)
        self.assertEqual(self.body.get('1.0', 'end-1c'), '앞부분 측정 중 뒷부분')
        self.panel.accept.invoke()
        self.assertEqual(self.body.get('1.0', 'end-1c'), '앞부분 측정하는 중 뒷부분')
        self.panel.revert()
        self.assertEqual(self.body.get('1.0', 'end-1c'), '앞부분 측정 중 뒷부분')
        self.assertFalse(list(self.folder.iterdir()))

    def test_stale_result_rejected_and_provider_and_scope_isolation(self):
        self.codex.return_value = self.reply
        self.panel.send()
        self.body.insert('end', '추가')
        self.until(lambda: self.panel.pending)
        self.panel.apply()
        self.assertIn('변경', self.app.status.get())
        self.assertTrue(self.body.get('1.0', 'end-1c').endswith('추가'))
        self.panel.reject()
        self.panel.include_history.set(True)
        self.panel.scope.set(self.doc.QUESTION)
        self.panel.provider.set('Claude Code')
        self.panel._content('추가 질문')
        claude = self.providers['Claude Code']
        claude.return_value = '새 답변'
        self.panel.send()
        self.until(lambda: not self.panel.cancel)
        data = json.loads(claude.call_args.args[0].split('\n')[-1])
        self.assertEqual((data['fields'], data['history']), ({}, []))
        self.assertIn('새 답변', self.panel.log.get('1.0', 'end'))
        self.panel.include_history.set(True)
        self.assertIn('새 답변', self.panel.prepare()[2])

    def test_late_response_cannot_change_another_document(self):
        stopped = threading.Event()
        def late(prompt, emit, cancel, **kwargs):
            if cancel.wait(2):
                stopped.set()
            return self.reply
        self.codex.side_effect = late
        self.panel.send()
        with patch('wr.gui.messagebox.askyesno', return_value=True):
            self.app.new_report()
        self.until(stopped.is_set)
        self.assertIsNone(self.panel.pending)
        self.assertFalse(self.panel.history)
        self.assertEqual(self.body.get('1.0', 'end-1c'), '')
        self.assertEqual(self.panel.log.get('1.0', 'end-1c'), '')

    def test_whole_form_proposal_and_opt_in_local_history(self):
        self.panel.scope.set(self.doc.WHOLE)
        self.app.figures = [{'file': f'figures/private_{n}.png', 'id': str(n), 'caption': f'그림 {n}'} for n in range(2)]
        self.app.tables = [{'rows': [['항목'], ['A']], 'caption': '표', 'extra': 'preserve'}]
        proposal = {'changes': {'abstract': '정리한 요약'},
                    'captions': [{'index': 0, 'caption': '비교한 결과'}],
                    'layout': [{'indices': [1, 0], 'position': 'after_progress', 'heightMm': 35}],
                    'tables': [{'index': 0, 'caption': '실험 조건'}]}
        self.codex.return_value = '정리했습니다.\n' + self.marker + '\n' + json.dumps(proposal)
        self.panel.send()
        self.until(lambda: self.panel.pending)
        self.assertNotIn('private_', self.codex.call_args.args[0])
        self.panel.apply()
        self.assertEqual(self.app.tables[0]['caption'], '실험 조건')
        self.assertEqual(self.app.tables[0]['extra'], 'preserve')
        self.assertEqual(self.app.figures[1]['caption'], '비교한 결과')
        self.assertEqual(self.app.figures[0]['pair_group'], self.app.figures[1]['pair_group'])
        self.app.form_file = self.folder / 'a.wr.json'
        self.app.save_report()
        self.assertEqual(self.doc.load_history(self.app.form_file), [])
        self.app.config.update(ai_save_history=True)
        self.app.save_report()
        self.panel.document_changed()
        self.assertEqual(len(self.panel.history), 1)
        self.assertNotIn(self.question, self.app.form_file.read_text(encoding='utf-8'))
        with patch('wr.ai_panel.messagebox.askyesno', return_value=True):
            self.panel.clear()
        self.assertFalse(self.doc.load_history(self.app.form_file))

    def test_prompt_box_claims_keyboard_focus(self):
        # The WebView2 preview can keep the Windows focus while Tk still records the
        # prompt box as focused, and Tk then ignores a plain focus request.
        ui = self.panel
        with patch.object(ui.composer, 'focus_force') as claim:
            self.codex.return_value = self.reply
            ui.send()
            self.until(lambda: ui.pending)
            claim.reset_mock()
            ui.retry()
            claim.assert_called()
            claim.reset_mock()
            ui.suggest('요약을 다듬어 주세요.')
            claim.assert_called()
            self.assertEqual(ui.composer.get('1.0', 'end-1c'), '요약을 다듬어 주세요.')
            claim.reset_mock()
            ui.composer.event_generate('<Button-1>', x=4, y=4)
            self.root.update()
            claim.assert_called()
            claim.reset_mock()
            self.app.toggle_ai(True)
            self.root.update()
            claim.assert_called()


if __name__ == '__main__':
    unittest.main()
