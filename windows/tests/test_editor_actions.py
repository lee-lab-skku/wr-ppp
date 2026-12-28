"""Native formatting and figure dialog actions must produce savable reports."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'windows'))


@unittest.skipUnless(os.name == 'nt', 'Native Windows Tk test')
class EditorActionTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from wr.gui import App
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WR_CONFIG=str(directory / 'config.json')))
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.app = App(root)
        self.app.form_file = directory / 'report.wr.json'
        self.text = self.app.texts['abstract']

    def format_selection(self, original, marker, expected, end='end'):
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', original)
        # Windows Ctrl+A selects through 'end', not 'end-1c'.
        self.text.tag_add('sel', '1.0', end)
        self.app.apply_markdown(marker)
        self.assertEqual(self.text.get('1.0', 'end-1c'), expected)
        source = self.app.save_report()
        saved = json.loads(self.app.form_file.read_text(encoding='utf-8'))
        self.assertEqual(saved['abstract'], expected)
        return source.read_text(encoding='utf-8')

    def test_ctrl_a_does_not_format_the_synthetic_newline(self):
        for marker, expected, latex in [
            ('**', '**Hello**', r'\textbf{Hello}'),
            ('*', '*Hello*', r'\emph{Hello}'),
            ('$', '$Hello$', '$Hello$'),
            ('## ', '## Hello', r'{\bfseries Hello}'),
            ('- ', '- Hello', r'\item Hello'),
        ]:
            with self.subTest(marker=marker):
                self.assertIn(latex, self.format_selection('Hello', marker, expected))

    def test_multiline_formatting_preserves_blank_lines_and_hard_breaks(self):
        for marker, expected, latex in [
            ('**', '  **A**  \n\n**B**\n', r'\textbf{A}\\'),
            ('*', '  *A*  \n\n*B*\n', r'\emph{A}\\'),
            ('$', '  $A$  \n\n$B$\n', r'$A$\\'),
            ('## ', '##   A  \n\n## B\n', r'{\bfseries B}'),
            ('- ', '-   A  \n\n- B\n', r'\item B'),
        ]:
            with self.subTest(marker=marker):
                self.assertIn(latex, self.format_selection('  A  \n\nB\n', marker, expected))
        self.format_selection('A\nB', '- ', '- A\nB', end='2.0')

    def test_no_selection_leaves_cursor_between_inline_markers(self):
        self.app.apply_markdown('$')
        self.text.insert('insert', 'x')
        self.assertEqual(self.text.get('1.0', 'end-1c'), '$x$')

    def test_dialog_moves_a_pair_into_a_section_reusing_its_group_name(self):
        from tkinter import ttk
        from wr import core
        # The second pair uses the implicit after_plans default.
        figures = [
            {'file': f'figures/{i}.png', 'id': f'id{i}', 'caption': f'caption{i}',
             'pair_group': 'legacy', 'pair_order': i % 2, 'height_mm': 40 + i,
             **({'position': 'after_progress'} if i < 2 else {})}
            for i in range(4)
        ]
        self.app.figures = [f.copy() for f in figures]
        self.assertEqual(core.form_source(self.app.values()).count(r'\ReportFigurePair{'), 2)
        with patch.object(self.app, 'button') as button:
            self.app.figure_dialog(index=1)
            frame, _, apply = button.call_args.args
            position = next(w for w in frame.master.winfo_children() if isinstance(w, ttk.Combobox))
            position.set('Plans 뒤')
            apply()
        source = self.app.save_report()
        self.assertEqual(source.read_text(encoding='utf-8').count(r'\ReportFigurePair{'), 2)
        saved = json.loads(self.app.form_file.read_text(encoding='utf-8'))['figures']
        group = saved[0]['pair_group']
        self.assertNotEqual(group, 'legacy')
        self.assertEqual(saved[:2], [dict(f, position='after_plans', pair_group=group) for f in figures[:2]])
        self.assertEqual(saved[2:], figures[2:])


if __name__ == '__main__':
    unittest.main()
