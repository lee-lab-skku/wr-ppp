"""Native GUI preservation and stale browser callback tests."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'windows'))


@unittest.skipUnless(os.name == 'nt', 'Native Windows Tk test')
class EditorGuiTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from wr.gui import App
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        config = patch.dict(os.environ, WR_CONFIG=str(self.directory / 'config.json'))
        config.start()
        self.addCleanup(config.stop)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app = App(self.root)
        self.app.form_file = self.directory / 'report.wr.json'
        self.app.fields['title'].set('Original')
        self.app.form_values = {'extra': {'retain': True}}
        self.app.save_report()
        from wr.visual_editor import FormBackend
        self.backend = FormBackend(self.app.form_file)
        self.state = self.backend.load()

    def update(self):
        return (self.app.form_file.resolve(), json.loads(self.app.form_file.read_text(encoding='utf-8')),
                self.backend.expected, self.backend.tex_expected)

    def test_extra_fields_survive_gui_and_browser(self):
        self.state['title'] = 'Browser'
        self.backend.save(self.state)
        self.app.apply_visual_values(self.update())
        self.app.save_report()
        values = json.loads(self.app.form_file.read_text(encoding='utf-8'))
        self.assertEqual(values['title'], 'Browser')
        self.assertEqual(values['extra'], {'retain': True})

    def test_entered_number_is_cleared_only_once_recorded(self):
        built = {'pages': 1, 'pdf': 'report.pdf', 'serial': '1', 'week-label': '2026-12-W5', 'serial_hint': '', 'record_error': ''}
        for here, error, remaining in ((False, '', ''), (True, '', '1'), (False, 'denied', '1')):
            with self.subTest(here=here, error=error), \
                    patch.object(self.app, 'task', lambda work, done: done(dict(built, record_error=error))), \
                    patch('wr.gui.messagebox.showwarning') as warning, patch('os.startfile', create=True):
                self.app.here.set(here)
                self.app.serial.set('1')
                self.app.build_report()
                self.assertEqual(self.app.serial.get(), remaining)
                self.assertEqual(warning.called, bool(error))

    def test_date_and_number_do_not_carry_over_to_another_report(self):
        today = self.app.date.get()
        other = self.directory / 'other.tex'
        other.write_text('contents', encoding='utf-8')
        opened = (('new_report', 'wr.gui.messagebox.askyesno', True),
                  ('open_form', 'wr.gui.filedialog.askopenfilename', str(self.app.form_file)),
                  ('open_tex', 'wr.gui.filedialog.askopenfilename', str(other)),
                  ('copy_template', 'wr.gui.filedialog.asksaveasfilename', str(self.directory / 'copy.tex')))
        for action, dialog, answer in opened:
            with self.subTest(action=action), patch(dialog, return_value=answer):
                self.app.date.set('2026-11-26')
                self.app.serial.set('13')
                getattr(self.app, action)()
                self.assertEqual((self.app.date.get(), self.app.serial.get()), (today, ''))

    def test_window_left_open_follows_today_unless_a_date_was_chosen(self):
        dates = []
        with patch.object(self.app, 'task'), patch('wr.gui.core.metadata', dates.append):
            self.app.default_date = '2026-12-24'
            for entered in ('2026-12-24', '2026-11-26'):
                self.app.date.set(entered)
                self.app.build_report()
        self.assertEqual(dates, [self.app.default_date, '2026-11-26'])
        self.assertNotEqual(self.app.default_date, '2026-12-24')

    def test_browser_view_saves_preserve_assistant_until_report_changes(self):
        ai = self.app.ai
        ai._content('아직 전송하지 않은 질문')
        ai.reference = '참고한 보고서'
        document = self.app.preview.document
        undo = ai.undo = (document, {'title': ('Before', 'Original')})
        running = ai.cancel = threading.Event()
        # Opening the browser and switching views both save the same state.
        for _ in range(2):
            self.backend.save(self.state)
            self.app.apply_visual_values(self.update())
            self.assertEqual(self.app.preview.document, document)
            self.assertEqual(ai.composer.get('1.0', 'end-1c'), '아직 전송하지 않은 질문')
            self.assertEqual(ai.reference, '참고한 보고서')
            self.assertIs(ai.undo, undo)
            self.assertIs(ai.cancel, running)
            self.assertFalse(running.is_set())

        self.state['title'] = 'Browser edit'
        self.backend.save(self.state)
        self.app.apply_visual_values(self.update())
        self.assertEqual(self.app.fields['title'].get(), 'Browser edit')
        self.assertTrue(running.is_set())
        self.assertIsNone(ai.undo)
        self.assertNotEqual(self.app.preview.document, document)

    def test_unchanged_browser_save_preserves_unsaved_native_input(self):
        self.app.fields['title'].set('Still editing')
        self.backend.save(self.state)
        self.app.apply_visual_values(self.update())
        self.app.save_report()
        self.assertEqual(self.update()[1]['title'], 'Still editing')

    def test_ai_page_estimate_requires_current_document_and_render(self):
        from wr.ai_document import WHOLE
        preview = self.app.preview
        self.root.update()
        self.app.ai.scope.set(WHOLE)

        def publish():
            # Drive the native render without starting a WebView or a timer.
            with patch.object(preview, 'after', return_value=None):
                preview._capture()
                preview.future.result(timeout=5)
                preview._publish()
            return {'type': 'pages', 'document': preview.document, 'revision': preview.revision,
                    'count': 4, 'zoom': 80}

        def prompt():
            return self.app.ai.prepare()[2]

        first = publish()
        preview._receive(first)
        self.assertIn('예상 분량은 4쪽', prompt())
        self.app.view_mode.set('write')
        self.app.change_view()
        self.app.texts['Progress'].insert('1.0', '수정 중')
        self.assertNotIn('예상 분량은', prompt())  # Before the Tk event loop runs.
        self.root.update()
        preview._receive(first)
        self.assertEqual(preview.page_count, 0)
        self.assertNotIn('예상 분량은', prompt())

        second = publish()
        preview._receive(first)
        self.assertEqual(preview.page_count, 0)
        preview._receive(second)
        self.assertEqual(preview.page_count, 4)
        with patch('wr.gui.messagebox.askyesno', return_value=True):
            self.app.new_report()
        self.app.ai.scope.set(WHOLE)
        preview._receive(second)
        self.assertNotIn('예상 분량은', prompt())
        third = publish()
        preview._receive({**third, 'document': second['document']})
        self.assertEqual(preview.page_count, 0)
        preview._receive({**third, 'count': 1})
        self.assertIn('예상 분량은 1쪽', prompt())
        preview.host.inbox.put(json.dumps({'type': 'edit', 'document': preview.document,
                                           'field': 'progress', 'before': '', 'value': '새 내용'}))
        self.assertNotIn('예상 분량은', prompt())

    def test_unsaved_gui_text_is_not_overwritten_by_browser_callback(self):
        from report_editor.persistence import ConflictError
        self.app.texts['Progress'].insert('1.0', 'Unsaved form text')
        self.state['title'] = 'Browser'
        self.backend.save(self.state)
        self.app.apply_visual_values(self.update())
        self.assertEqual(self.app.texts['Progress'].get('1.0', 'end-1c'), 'Unsaved form text')
        with self.assertRaises(ConflictError):
            self.app.save_report()
        self.assertEqual(json.loads(self.app.form_file.read_text(encoding='utf-8'))['title'], 'Browser')

    def test_delayed_callback_does_not_adopt_a_newer_fingerprint(self):
        self.state['title'] = 'First'
        self.backend.save(self.state)
        first = deepcopy(self.update())
        self.state['title'] = 'Second'
        self.backend.save(self.state)
        second = self.update()
        self.app.apply_visual_values(first)
        self.assertEqual(self.app.fields['title'].get(), 'Original')
        self.app.apply_visual_values(second)
        self.assertEqual(self.app.fields['title'].get(), 'Second')
        self.app.save_report()
        self.assertEqual(json.loads(self.app.form_file.read_text(encoding='utf-8'))['title'], 'Second')

    def test_a4_input_waiting_in_bridge_is_included_in_save(self):
        preview = self.app.preview
        preview.host.inbox.put(json.dumps({'type': 'edit', 'document': preview.document,
                                           'field': 'progress', 'before': '', 'value': '  **결과**\n'}))
        source = self.app.save_report()
        self.assertEqual(json.loads(self.app.form_file.read_text(encoding='utf-8'))['Progress'], '  **결과**\n')
        self.assertIn(r'\textbf{결과}', source.read_text(encoding='utf-8'))

    def test_a4_edits_do_not_overwrite_newer_form_input_or_another_document(self):
        preview = self.app.preview
        edit = {'type': 'edit', 'document': preview.document, 'field': 'title',
                'before': 'Original', 'value': 'Delayed'}
        self.app.fields['title'].set('Newer')
        preview._receive(edit)
        self.assertEqual(self.app.fields['title'].get(), 'Newer')
        self.app.fields['title'].set('Original')
        preview.reset_document()
        preview._receive(edit)
        self.assertEqual(self.app.fields['title'].get(), 'Original')
        self.app.source = self.directory / 'main.tex'
        preview._receive({**edit, 'document': preview.document})
        self.assertEqual(self.app.fields['title'].get(), 'Original')

    def test_old_layout_does_not_reorder_replaced_figures(self):
        preview = self.app.preview
        self.app.figures = [{'file': 'figures/a.png', 'id': 'first', 'caption': '원본'},
                            {'file': 'figures/b.png', 'id': 'second', 'caption': '설명'}]
        preview.rendered_figures[1] = deepcopy(self.app.figures)
        layout = {'type': 'layout', 'document': preview.document, 'revision': 1,
                  'layout': [{'position': 'after_abstract', 'indices': [1, 0], 'heightMm': 35}]}
        self.app.figures[0]['caption'] = '변경됨'
        preview._receive(layout)
        self.assertEqual([f['id'] for f in self.app.figures], ['first', 'second'])
        self.assertFalse(preview.undo_layouts)
        preview.rendered_figures[2] = deepcopy(self.app.figures)
        preview._receive({**layout, 'revision': 2})
        self.assertEqual([f['id'] for f in self.app.figures], ['second', 'first'])
        self.assertEqual(self.app.figures[1]['caption'], '변경됨')
        self.app.save_report()
        self.assertIn(r'\ReportFigurePair{figures/b.png}', self.app.form_file.with_suffix('.tex').read_text(encoding='utf-8'))
        preview.reset_document()
        self.assertFalse(preview.undo_layouts)


if __name__ == '__main__':
    unittest.main()
