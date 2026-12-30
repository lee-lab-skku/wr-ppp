import argparse
import json
from pathlib import Path
import sys

from . import core


def main(argv=None):
    parser = argparse.ArgumentParser(description='Weekly Report — Windows native tools')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('gui')
    setup = commands.add_parser('setup')
    for key in ('pdf-output', 'tex-bin'):
        setup.add_argument('--' + key)
    commands.add_parser('preflight')
    diagnostic = commands.add_parser('self-test')
    diagnostic.add_argument('--output', type=Path, required=True)
    skills = commands.add_parser('install-skills')
    skills.add_argument('--services', required=True, help='agents,claude,antigravity (codex,gemini,copilot alias agents)')
    skills.add_argument('--replace-existing', action='store_true')
    meta = commands.add_parser('report-metadata')
    meta.add_argument('--date')
    build = commands.add_parser('report-build')
    build.add_argument('source', nargs='?', default='main.tex')
    build.add_argument('--here', action='store_true')
    build.add_argument('--date')
    build.add_argument('--serial')
    commands.add_parser('test')
    args = parser.parse_args(argv)
    try:
        config = core.read_config(validate=args.command != 'setup')
        if args.command == 'gui':
            from .gui import run
            run()
        elif args.command == 'setup':
            for key in ('pdf_output', 'tex_bin'):
                value = getattr(args, key)
                if value is not None:
                    config[key] = value
            core.save_config(config)
            print(core.config_path())
        elif args.command == 'preflight':
            print(json.dumps(core.preflight(config), ensure_ascii=False, indent=2))
        elif args.command == 'self-test':
            import tkinter as tk
            from .gui import App
            from pypdf import PdfReader
            root = tk.Tk()
            root.withdraw()
            app = App(root)
            root.update()
            assert len(app.texts) == 5
            assert (core.ROOT / 'weekly-report.sty').is_file()
            core.atomic_write(args.output, json.dumps({'gui': 'ok', 'pdf_library': PdfReader.__name__,
                               'resources': str(core.ROOT), 'date': core.metadata('2026-08-31')}, ensure_ascii=False))
            root.destroy()
        elif args.command == 'install-skills':
            from .skills import install
            print(json.dumps(install(args.services.split(','), replace=args.replace_existing), ensure_ascii=False, indent=2))
        elif args.command == 'report-metadata':
            print(core.tsv([['schema', 'report-metadata/v1'], *core.metadata(args.date).items()]), end='')
        elif args.command == 'report-build':
            result = core.build_report(args.source, config, args.date, args.serial, args.here)
            print(result['pdf'])
            for message in filter(None, (result['serial_hint'], result['record_error'])):
                print(message, file=sys.stderr)
            if result['record_error']:
                return 1
        elif args.command == 'test':
            import tempfile
            import shutil
            with tempfile.TemporaryDirectory(prefix='wr-template-') as tmp:
                source = Path(tmp) / 'template' / 'template.tex'
                source.parent.mkdir()
                shutil.copyfile(core.ROOT / 'template.tex', source)
                result = core.build_report(source, dict(config, pdf_output=tmp), serial=1)
                core.atomic_write(core.ROOT / 'template.pdf', Path(result['pdf']).read_bytes())
                print(core.ROOT / 'template.pdf')
        return 0
    except Exception as error:
        print(f'{type(error).__name__}: {error}', file=sys.stderr)
        return 1
