"""Shared browser transport and both persistence adapters, without TeX or a GUI."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'windows'))

from report_editor import TEMPLATE
from report_editor.server import VisualEditorServer
from report_editor.state_to_tex import render
from report_editor.tex_backend import TexBackend
from wr.visual_editor import VisualEditorServer as NativeEditorServer


def sample_state():
    return {'title': 'Report', 'author': 'Author', 'project': 'Project',
            'abstract': 'Summary', 'weekStart': '2026-09-21',
            'flow': [{'type': 'block', 'id': box, 'boxId': box, 'text': 'Result.'}
                     for box in ('progress', 'problems', 'plans')]}


class EditorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='editor test ')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.source = self.root / 'main.tex'
        self.original = render(sample_state())
        self.source.write_text(self.original, encoding='utf-8')

    def start(self, server):
        url = server.start()
        self.addCleanup(server.stop)
        return url

    def post(self, url, path, data, content_type='application/json'):
        base, token = url.split('/?')
        request = Request(base + path + '?' + token, data=data,
                          headers={'Content-Type': content_type})
        return urlopen(request, timeout=5)

    def test_tex_session_saves_separate_output_and_uploads_original(self):
        backend = TexBackend(self.source, week_start='2026-09-21')
        url = self.start(VisualEditorServer(backend))
        with urlopen(url, timeout=5) as response:
            html = response.read().decode('utf-8')
        self.assertIn('2026-09-21', html)
        self.assertIn('/api/state?token=', html)
        self.assertFalse(backend.output.exists())
        state = backend.load()
        state['title'] = 'Edited report'
        with self.post(url, '/api/state', json.dumps({'revision': 0, 'state': state}).encode()) as response:
            self.assertEqual(response.status, 200)
        self.assertIn('Edited report', backend.output.read_text(encoding='utf-8'))
        self.assertEqual(self.source.read_text(encoding='utf-8'), self.original)
        self.assertEqual(backend.load()['title'], 'Edited report')

        image = b'original-image-bytes'
        body = (b'--boundary\r\nContent-Disposition: form-data; name="image"; filename="plot.png"\r\n'
                b'Content-Type: image/png\r\n\r\n' + image + b'\r\n--boundary--\r\n')
        with self.post(url, '/api/image', body, 'multipart/form-data; boundary=boundary') as response:
            path = json.load(response)['path']
        self.assertEqual((self.root / path).read_bytes(), image)
        with urlopen(url.split('/?')[0] + '/' + path, timeout=5) as response:
            self.assertEqual(response.read(), image)

        saved = backend.output.read_bytes()
        with self.assertRaises(HTTPError) as failure:
            self.post(url, '/api/state', b'{}')
        self.assertEqual(failure.exception.code, 400)
        self.assertEqual(backend.output.read_bytes(), saved)

    def test_native_session_keeps_form_persistence_and_callback(self):
        form = self.root / 'report.wr.json'
        values = {'title': 'Native', 'author': 'Author', 'project': 'Project',
                  'abstract': 'Summary', 'Progress': 'Result.', 'Problems': 'None.',
                  'Plans': 'Next.', 'tables': [], 'figures': []}
        form.write_text(json.dumps(values), encoding='utf-8')
        saved = []
        server = NativeEditorServer(form, TEMPLATE, on_save=saved.append)
        url = self.start(server)
        with urlopen(url, timeout=5) as response:
            html = response.read().decode()
            self.assertIn('Native', html)
        state = server.backend.load()
        state['title'] = 'Native edit'
        with self.post(url, '/api/state', json.dumps({'revision': 0, 'state': state}).encode()) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(form.read_text(encoding='utf-8'))['title'], 'Native edit')
        self.assertIn('Native edit', form.with_suffix('.tex').read_text(encoding='utf-8'))
        self.assertEqual(saved[0]['title'], 'Native edit')

    def test_served_state_cannot_close_its_script_element(self):
        self.source.write_text(self.original.replace('Result.', 'Result </script><b>x.', 1), encoding='utf-8')
        backend = TexBackend(self.source)
        self.assertIn('</script>', json.dumps(backend.load()))
        with urlopen(self.start(VisualEditorServer(backend)), timeout=5) as response:
            html = response.read().decode('utf-8')
        start = html.index('<script id="state-json" type="application/json">')
        embedded = html[html.index('>', start) + 1:html.index('</script>', start)]
        self.assertIn('<\\/script>', embedded)
        self.assertEqual(json.loads(embedded), backend.load())

    def test_katex_assets_share_one_pinned_cdn_version_with_integrity(self):
        html = TEMPLATE.read_text(encoding='utf-8')
        tags = re.findall(r'<(?:link|script)\b[^>]*cdnjs\.cloudflare\.com/ajax/libs/KaTeX/[^>]*>', html)
        versions = {re.search(r'/KaTeX/([^/]+)/katex\.min\.(?:css|js)"', tag).group(1) for tag in tags}
        self.assertEqual(len(tags), 2, tags)
        self.assertEqual(len(versions), 1, versions)
        for tag in tags:
            self.assertRegex(tag, r'integrity="sha512-[A-Za-z0-9+/]{86}=="')
            self.assertIn('crossorigin="anonymous"', tag)
        # The editor ships no KaTeX code, styles or fonts of its own.
        self.assertNotIn('@font-face', html)
        self.assertNotIn('data:font/', html)

    def test_stale_revision_cannot_overwrite_newer_tab(self):
        backend = TexBackend(self.source)
        url = self.start(VisualEditorServer(backend))
        state = backend.load()
        state['title'] = 'First tab'
        payload = json.dumps({'revision': 0, 'state': state}).encode()
        with self.post(url, '/api/state', payload) as response:
            self.assertEqual(json.load(response)['revision'], 1)
        state['title'] = 'Stale tab'
        with self.assertRaises(HTTPError) as failure:
            self.post(url, '/api/state', json.dumps({'revision': 0, 'state': state}).encode())
        self.assertEqual(failure.exception.code, 409)
        self.assertIn('First tab', backend.output.read_text())
        self.assertNotIn('Stale tab', backend.output.read_text())

    def test_guard_and_output_checks_leave_sources_untouched(self):
        self.source.write_text(self.original.replace(r'\begin{document}',
                                                    r'\newcommand{\custom}{value}' + '\n' + r'\begin{document}'),
                               encoding='utf-8')
        before = self.source.read_bytes()
        backend = TexBackend(self.source)
        backend.save(backend.load())
        self.assertEqual(backend.output.read_bytes(), before)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertTrue(self.source.with_name('main.edited.tex').exists())
        with self.assertRaisesRegex(ValueError, 'already exists'):
            TexBackend(self.source, self.source)
        outside = self.root / 'other'
        outside.mkdir()
        with self.assertRaisesRegex(ValueError, 'beside the source'):
            TexBackend(self.source, outside / 'edited.tex')

    def test_native_source_entry_and_package_import_from_another_directory(self):
        result = subprocess.run([sys.executable, str(ROOT / 'windows/weekly_report.py'), '--help'],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        script = ('import sys; sys.path.insert(0, ' + repr(str(ROOT / 'windows')) + '); '
                  'before = list(sys.path); import wr; assert sys.path == before')
        result = subprocess.run([sys.executable, '-c', script], cwd=self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_entry_points_resolve_resources_from_another_directory(self):
        guard = subprocess.run([sys.executable, str(ROOT / 'scripts/check_roundtrip.py'), str(self.source)],
                               cwd=self.root, capture_output=True, text=True)
        self.assertEqual(guard.returncode, 0, guard.stderr + guard.stdout)
        help_result = subprocess.run([sys.executable, str(ROOT / 'scripts/report-edit'), '--help'],
                                     cwd=self.root, capture_output=True, text=True)
        self.assertEqual(help_result.returncode, 0, help_result.stderr)


if __name__ == '__main__':
    unittest.main()
