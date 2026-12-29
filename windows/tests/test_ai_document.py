"""Offline checks for report-scoped AI conversations and reviewed form edits."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'windows'), str(ROOT)]

from wr import ai_document as doc, ai_writing, core


class LocalDataTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.enterContext(patch.object(core, 'STATE_ROOT', self.directory / 'state'))

    def test_history_is_local_and_isolated_by_full_report_path(self):
        first = self.directory / '첫째' / 'report.wr.json'
        second = self.directory / '둘째' / first.name
        first.parent.mkdir()
        first.write_text('original', encoding='utf-8')
        messages = [dict(provider='Claude', scope=doc.SECTION, question=f'질문 {i}', answer='답변')
                    for i in range(42)]
        self.assertEqual(doc.load_history(first), [])
        doc.store_history(first, messages)
        private_path = doc.history_path(first)
        self.assertTrue(private_path.is_relative_to(core.STATE_ROOT))
        self.assertNotIn('report.wr.json', private_path.name)
        self.assertEqual(doc.load_history(first.parent / '..' / '첫째' / first.name), messages[-40:])
        self.assertEqual(doc.load_history(second), [])
        doc.store_history(second, messages[:2])
        doc.store_history(first, [])
        self.assertFalse(private_path.exists())
        self.assertEqual(doc.load_history(first), [])
        self.assertEqual(doc.load_history(second), messages[:2])
        self.assertEqual(first.read_text(encoding='utf-8'), 'original')
        self.assertEqual(list(first.parent.iterdir()), [first])
        self.assertFalse(second.exists())

    def test_malformed_and_excessive_history_rejected(self):
        report = self.directory / 'report.wr.json'
        path = doc.history_path(report)
        path.parent.mkdir(parents=True)
        for invalid in ('{', '{}', '[null]', '[{"question":"missing fields"}]'):
            path.write_text(invalid, encoding='utf-8')
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                doc.load_history(report)
        with path.open('wb') as stream:
            stream.truncate(8 * 1024 * 1024 + 1)
        with self.assertRaisesRegex(ValueError, '기록'):
            doc.load_history(report)

    def test_reference_text_only_reads_the_selected_document(self):
        secret = self.directory / 'other.txt'
        secret.write_text('비공개', encoding='utf-8')
        for suffix in ('.txt', '.MD', '.tex'):
            path = self.directory / ('참조' + suffix)
            text = '근거\n' + r'\input{other.txt}'
            path.write_text(text, encoding='utf-8-sig')
            self.assertEqual(doc.read_reference(path), text)
        path = self.directory / 'REPORT.WR.JSON'
        data = {'title': '연구 제목', 'abstract': '요약 원문', 'Progress': '실험 결과',
                'figures': [{'file': str(secret), 'caption': '비공개'}], 'extra': '비공개'}
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8-sig')
        result = doc.read_reference(path)
        self.assertIn('연구 제목', result)
        self.assertIn('요약 원문', result)
        self.assertIn('실험 결과', result)
        self.assertNotIn('비공개', result)
        self.assertNotIn(str(secret), result)

    def test_reference_bounds_and_pdf_extraction(self):
        for name, content in (('a.txt', ' \n'), ('a.md', 'A' * 60001), ('a.exe', '실행 파일'),
                              ('a.wr.json', '[]'), ('empty.wr.json', '{}')):
            path = self.directory / name
            path.write_text(content, encoding='utf-8')
            with self.subTest(name=name), self.assertRaises(ValueError):
                doc.read_reference(path)
        pdf = self.directory / 'report.pdf'
        pdf.touch()
        with patch('pypdf.PdfReader') as reader:
            reader.return_value.pages = [SimpleNamespace(extract_text=lambda: '첫 쪽'),
                                         SimpleNamespace(extract_text=lambda: '다음 쪽')]
            self.assertEqual(doc.read_reference(pdf), '첫 쪽\n\n다음 쪽')
            reader.return_value.pages = [SimpleNamespace(extract_text=lambda: None)]
            with self.assertRaises(ValueError):
                doc.read_reference(pdf)
            reader.return_value.pages *= 21
            with self.assertRaisesRegex(ValueError, '20'):
                doc.read_reference(pdf)
            reader.reset_mock()
            with pdf.open('wb') as stream:
                stream.truncate(12 * 1024 * 1024 + 1)
            with self.assertRaisesRegex(ValueError, '12'):
                doc.read_reference(pdf)
            reader.assert_not_called()


@unittest.skipUnless(os.name == 'nt', 'Native Windows Tk selection and undo tests')
class DocumentTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from wr.gui import App

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        # Use the real Tk selection, undo and snapshot routines without starting
        # a WebView, an AI provider, a report server or a settings session.
        app = self.app = SimpleNamespace(
            source=None, config={}, preview=Mock(document=7), editor_tabs=Mock(), jump_to_section=Mock(),
            fields={key: tk.StringVar(root, value=key) for key in ('title', 'author', 'project')},
            texts={key: tk.Text(root, undo=True, exportselection=False)
                   for key in ('abstract', 'Progress', 'Problems', 'Plans', 'LaTeX')},
            figures=[{'id': 'a', 'file': 'figures/first.png', 'caption': '왼쪽', 'extra': {'keep': True}},
                     {'id': 'b', 'file': 'figures/second.png', 'caption': '오른쪽'}],
            tables=[{'rows': [['A', 'B']], 'caption': '표', 'internal': 'keep'}])
        app.editor_tabs.index.return_value = 1
        app.preview_values = lambda: App.preview_values(app)
        app.current_section = lambda: App.current_section(app)
        self.body = app.texts['Progress']
        self.body.insert('1.0', '앞쪽\n원문 뒤쪽')
        self.body.edit_reset()
        self.enterContext(patch.object(core, 'atomic_write', side_effect=AssertionError('Unexpected save')))
        self.enterContext(patch.object(core, 'build_report', side_effect=AssertionError('Unexpected build')))

    def test_selection_preserves_surrounding_text_and_one_step_undo(self):
        self.body.tag_add('sel', '2.0', '2.2')
        snapshot = doc.capture(self.app, doc.SELECTION)
        self.assertEqual(snapshot.fields, {'selection': '원문'})
        self.assertIsNone(snapshot.figures)
        self.assertIsNone(snapshot.tables)
        self.assertIn('Progress', snapshot.label)
        changes = snapshot.proposal(ai_writing.Reply('수정', {'selection': '**수정된 문장**'}))
        self.app.editor_tabs.index.return_value = 3
        doc.apply_changes(self.app, snapshot.document, changes)
        self.assertEqual(self.body.get('1.0', 'end-1c'), '앞쪽\n**수정된 문장** 뒤쪽')
        self.assertEqual(self.app.texts['Plans'].get('1.0', 'end-1c'), '')
        self.app.preview.refresh.assert_called_once_with(delay=0)
        self.body.edit_undo()
        self.assertEqual(self.body.get('1.0', 'end-1c'), '앞쪽\n원문 뒤쪽')

    def test_selection_excludes_tk_terminal_newline_and_guards_empty_input(self):
        with self.assertRaises(ValueError):
            doc.capture(self.app, doc.SELECTION)
        self.body.tag_add('sel', '2.2', '2.3')
        with self.assertRaises(ValueError):
            doc.capture(self.app, doc.SELECTION)
        self.body.tag_add('sel', '1.0', 'end')
        self.assertEqual(doc.capture(self.app, doc.SELECTION).fields, {'selection': '앞쪽\n원문 뒤쪽'})

    def test_scopes_and_read_only_source(self):
        app = self.app
        app.preview.host.drain_messages.side_effect = lambda: self.body.insert('end', ' 반영')
        snapshot = doc.capture(app, doc.SECTION)
        self.assertEqual(snapshot.fields, {'Progress': '앞쪽\n원문 뒤쪽 반영'})
        with self.assertRaises(ValueError):
            snapshot.proposal(ai_writing.Reply('범위 밖', {'Plans': '수정'}))
        app.preview.host.drain_messages.side_effect = None
        self.assertEqual(doc.capture(app, doc.QUESTION).fields, {})
        app.editor_tabs.index.return_value = 4
        with self.assertRaises(ValueError):
            doc.capture(app, doc.SECTION)
        app.source = Path('main.tex')
        app.texts['LaTeX'].insert('1.0', '저장 전 원문')
        source = doc.capture(app, doc.SOURCE)
        self.assertEqual(source.fields, {'LaTeX': '저장 전 원문'})
        self.assertEqual(doc.capture(app, doc.QUESTION).fields, {})
        with self.assertRaises(ValueError):
            source.proposal(ai_writing.Reply('수정', {'LaTeX': '변경'}))
        with self.assertRaises(ValueError):
            doc.capture(app, doc.WHOLE)
        with self.assertRaises(ValueError):
            doc.apply_changes(app, snapshot.document, {'title': ('title', '바꾸기')})

    def test_whole_form_layout_table_and_text_changes_round_trip(self):
        app = self.app
        original = app.preview_values()
        shot = doc.capture(app, doc.WHOLE)
        self.assertEqual(set(shot.fields), set(doc.TEXT_FIELDS))
        raw = '제안\n' + ai_writing.MARKER + '\n' + json.dumps({
            'changes': {'title': '결과', 'Progress': '측정 결과'},
            'layout': [{'position': 'after_progress', 'indices': [1, 0], 'heightMm': 35}],
            'captions': [{'index': 0, 'caption': '첫 실험'}],
            'tables': [{'index': 0, 'rows': [['A', '비교']]}]})
        reply = ai_writing.parse_reply(raw, shot.fields, figures=shot.figures, tables=shot.tables)
        changes = shot.proposal(reply)
        self.assertEqual(app.preview_values(), original)
        self.assertEqual(shot.figures, original['figures'])
        doc.apply_changes(app, shot.document, changes)
        self.assertEqual(app.fields['title'].get(), '결과')
        self.assertEqual(self.body.get('1.0', 'end-1c'), '측정 결과')
        self.assertEqual([f['id'] for f in app.figures], ['b', 'a'])
        self.assertEqual(app.figures[1]['caption'], '첫 실험')
        self.assertEqual(app.figures[1]['extra'], {'keep': True})
        self.assertEqual(app.figures[0]['pair_group'], app.figures[1]['pair_group'])
        self.assertEqual(app.tables[0], {'rows': [['A', '비교']], 'caption': '표', 'internal': 'keep'})
        self.assertIn('나란히', doc.describe('figures', app.figures))
        self.assertIn('비교', doc.describe('tables', app.tables))
        self.assertNotIn('internal', doc.describe('tables', app.tables))
        reverse = {k: (new, old) for k, (old, new) in changes.items()}
        doc.apply_changes(app, shot.document, reverse, undo=True)
        self.assertEqual(app.preview_values(), original)

    def test_invalid_layout_or_invalid_markdown_never_partly_apply(self):
        original = self.app.preview_values()
        shot = doc.capture(self.app, doc.WHOLE)
        with self.assertRaises(ValueError):
            shot.proposal(ai_writing.Reply('누락', layout=[
                {'indices': [1], 'position': 'after_progress', 'heightMm': 40}]))
        changes = shot.proposal(ai_writing.Reply('열린 수식', {'title': '제목', 'Progress': '$미완성'}))
        with self.assertRaises(ValueError):
            doc.apply_changes(self.app, shot.document, changes)
        self.assertEqual(self.app.preview_values(), original)
        self.app.preview.refresh.assert_not_called()

    def test_stale_bridge_input_blocks_whole_apply_and_undo(self):
        app = self.app
        shot = doc.capture(app, doc.WHOLE)
        changes = shot.proposal(ai_writing.Reply('제안', {'title': '제목', 'Progress': '바뀜'}))
        with self.assertRaises(ValueError):
            doc.apply_changes(app, shot.document + 1, changes)
        app.preview.host.drain_messages.side_effect = lambda: self.body.insert('end', ' 수정')
        with self.assertRaises(ValueError):
            doc.apply_changes(app, shot.document, changes)
        self.assertEqual(app.fields['title'].get(), 'title')
        self.assertTrue(self.body.get('1.0', 'end-1c').endswith(' 수정'))
        app.preview.host.drain_messages.side_effect = None
        shot = doc.capture(app, doc.WHOLE)
        changes = shot.proposal(ai_writing.Reply('제안', {'title': '제목', 'Progress': '바뀜'}))
        doc.apply_changes(app, shot.document, changes)
        self.body.insert('end', ' 이후 변경')
        reverse = {k: (new, old) for k, (old, new) in changes.items()}
        with self.assertRaises(ValueError):
            doc.apply_changes(app, shot.document, reverse, undo=True)
        self.assertEqual(app.fields['title'].get(), '제목')
        self.assertEqual(self.body.get('1.0', 'end-1c'), '바뀜 이후 변경')

    def test_attachment_change_after_capture_blocks_stale_layout(self):
        app = self.app
        shot = doc.capture(app, doc.WHOLE)
        changes = shot.proposal(ai_writing.Reply('제안', {'title': '제목'}, captions={1: '다른 설명'}))
        app.figures[0]['extra']['keep'] = False
        before = deepcopy(app.preview_values())
        with self.assertRaises(ValueError):
            doc.apply_changes(app, shot.document, changes)
        self.assertEqual(app.preview_values(), before)


if __name__ == '__main__':
    unittest.main()
