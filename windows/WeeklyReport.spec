# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import runpy
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs, copy_metadata

repo = Path(SPECPATH).parent
datas = [(str(repo / name), str(Path(name).parent)) for name in
         ('template.tex', 'weekly-report.sty', 'README.md', 'CONTRIBUTING.md',
          'LICENSE.txt', 'NOTICE.txt',
          'windows/README.md', 'windows/install-tex.ps1', 'windows/common.ps1',
          'report_editor/assets/editor.html')]
datas.append((str(repo / 'skills/wr-wr'), 'skills/wr-wr'))
datas.append((str(repo / 'docs'), 'docs'))
datas.append((str(repo / 'windows/wr/icons'), 'wr/icons'))
data, binaries, hiddenimports = collect_all('pypdf')
datas += data
# WebView2 reads its distribution version and loads the assemblies relative to
# its package. Importing clr also activates the pythonnet and clr_loader hooks.
datas += copy_metadata('dotnet-WebView2.WinForms')
binaries += collect_dynamic_libs('WebView2')
hiddenimports += ['WebView2', '_cffi_backend']
# clr_loader uses cffi's prebuilt backend. Its optional build tools pull in
# setuptools and vendored packages that the installed app never uses.
a = Analysis([str(repo / 'windows/weekly_report.py')], pathex=[str(repo / 'windows'), str(repo)],
             binaries=binaries, datas=datas, hiddenimports=hiddenimports,
             hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=['tzdata', 'setuptools'], noarchive=False)
collect_notices = runpy.run_path(str(repo / 'windows/distribution_licenses.py'))['collect_runtime']
a.datas += collect_notices(Path(workpath) / 'license-resources', a.scripts, binaries=a.binaries)
pyz = PYZ(a.pure)
gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name='WeeklyReport', console=False, upx=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name='WeeklyReportCLI', console=True, upx=False)
coll = COLLECT(gui, cli, a.binaries, a.datas, strip=False, upx=False, name='WeeklyReport')
