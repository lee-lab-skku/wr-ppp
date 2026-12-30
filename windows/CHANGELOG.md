<!-- markdownlint-disable MD024 -->

# Windows Implementation Changelog

This log records Windows internal changes and their validation evidence.
User-visible release changes and repository versions remain in the [root changelog](../CHANGELOG.md).
There is no independent Windows version sequence.
See [CONTRIBUTING.md](CONTRIBUTING.md#documenting-internal-changes) for entry conventions.

## Unreleased

### Changed

- Read and write the report numbers recorded per reporting week in the PDF output folder instead of counting its PDFs, using the same file and rules as `scripts/report-serials.sh`.
- Clear the serial number field once its value is recorded.
- Reset the date to today and clear the serial number when another report is opened, since the date now selects the recorded number.
  A window left open also follows today unless the author chose another date.

## 2026-12-29 &mdash; AI prompt box keyboard focus

Changes: [56022be](https://github.com/lee-lab-skku/wr-ppp/commit/56022be).

### Fixed

- Made the AI pane's prompt box claim the Windows keyboard focus when a quick prompt, **다시 요청**, opening the pane or a click in the box selects it.
  While the WebView2 preview held the focus in the Split or Preview view, Tk still recorded the box as focused and ignored the plain request, so no caret appeared until another window was activated.

### Validation

- Observed the fault on Windows in the installer from [Test and release run 52452912865](https://github.com/lee-lab-skku/wr-ppp/actions/runs/52452912865).
  After a quick prompt the box showed no caret, even on a click, in the Split and Preview views but not in Write, and switching to another window and back restored it.
- Added an offline panel test that requires the forced focus request on all four paths.
  All nine panel tests passed on Windows with Python 3.13.7 and Tk 8.6.12, from a source checkout of the change.
  On Linux with Python 3.15.2 and Tk 9.0.4 the new test failed against the previous code and passed with the change, through a local runner that bypassed the Windows-only skip and the icon tinting.
- In a source run of the change on Windows, the caret appeared at once after a quick prompt.
  That hand check reported the quick prompt only.

## 2026-12-29 &mdash; AI writing assistant and integrated A4 preview

Changes: [b0a9895](https://github.com/lee-lab-skku/wr-ppp/commit/b0a9895) and [892f0d2](https://github.com/lee-lab-skku/wr-ppp/commit/892f0d2), merged in [#7](https://github.com/lee-lab-skku/wr-ppp/pull/7).

### Changed

- Added **AI 계정 관리** with direct ChatGPT browser sign-in, account switching, plan permissions and optional OpenAI and Anthropic API keys.
  Direct credentials use Windows DPAPI. The writing panel retains Codex and Claude Code CLI connections and keeps existing provider preferences.
- Added a persistent light/dark setting for the native app and embedded preview. The paper retains its print colors.
- The AI panel shows CLI authentication methods, per-provider model choices, live progress and elapsed time.
  Model discovery sends no report text. Unavailable saved choices require reselection.
- Added an optional AI writing pane for Codex and Claude Code. Ctrl+K targets selected writing or A4 body text.
  Requests use a selected scope, optional reference text and writing rules. Users can compare, accept, reject or undo changes to text, figure layout and tables.
  Local conversation storage is opt-in and separate from report files.
- Added a resizable WebView2 preview beside the native writer, using the shared editor's A4 rendering and unsaved form or supported LaTeX input.
  The A4 sheet can edit the original Markdown and report fields, move and resize figures, pair or separate them, and undo or redo layout changes.
  Both panes use the same native form and save path. Existing LaTeX sources have a read-only preview.
  The external browser editor remains available. The Windows build collects the WebView2 bindings and their runtime notices.
- Applied VIA UI colors, spacing and controls to the Tk application and shared visual editor.
  The navigation switches the top bar between report actions and settings. PyInstaller includes the local Tk icons.

### Fixed

- Bound OpenAI and Claude API requests and conversation context to the ID stored with each key.
  Replacing a key in another window blocks requests under the previous registration. Older development keys without an ID require registration again.
- Preserved AI drafts, attachments, pending work and undo history when the browser saves unchanged report data.
- Excluded Tk's final newline from formatting and applied Markdown markers to individual lines.
  Moving a figure pair into a section that already uses its group name now keeps the two pairs distinct.
- Restricted A4 page estimates to the current document, render revision and report contents.
  A4 typing now updates only the changed text range, and figure clicks check the rendered attachment identities before opening settings.

### Validation

- Tested the local changes to [PR #7](https://github.com/lee-lab-skku/wr-ppp/pull/7) on Windows with Python 3.14.6.
  All 171 native Python tests outside the PowerShell suite and eight shared editor tests passed.
  Account tests used synthetic keys, Windows DPAPI and offline provider responses.
  Chrome, WebView2, geometry, inline rendering, save ordering and source preservation checks passed.
  XeLaTeX produced a one-page PDF with multiline math and two figure pairs in the same section, including all four captions.
  Two Windows PowerShell 5.1 checks also failed on the unchanged `b0a9895` baseline.
  The package check could not resolve `Get-FileHash`, and the TeX test fixture wrote a Korean path using the system encoding before reading it as UTF-8.
  No live API requests, packaging or installer builds were part of this review pass.
- Exercised native account selection, Windows credential storage, browser callbacks, token rotation, sign-out, API streaming and editing approval using synthetic credentials and offline responses.
  Checked the public OpenAI discovery document and signing-key endpoint. Testing did not grant account access or incur direct API charges.
- Added offline checks for model discovery and selection, authentication labels, cancellation, theme switching and review state.
  The browser and WebView2 tests cover dark mode, white paper and switching themes during an A4 edit.
- Tested Korean text revisions using synthetic input with Codex 0.163.0 and Claude Code 2.1.235.
  Offline checks cover streaming, cancellation, isolated prompts, local history and stale updates. The Tk/WebView2 smoke test exercises A4 selection, approval and undo with a simulated provider.
- On Windows with Python 3.14.6, checked the UI based on `474bd59` at 1440×920, 1200×800 and 900×700.
  Ran the Tk and WebView2 smoke tests, native and editor unit tests, A4 geometry check, Chrome editor, embedded preview and source preservation checks.
  Verified the title and figure order in a one-page XeLaTeX report after WebView2 pointer edits. Ran the source and packaged self-tests and opened the packaged GUI with the preview. No installer was built.
- [Test and release run 52444412964](https://github.com/lee-lab-skku/wr-ppp/actions/runs/52444412964) on `892f0d2` passed the Linux, macOS and Windows jobs, including packaging and installer checks.

## 2026-12-18 &mdash; Ghostscript 10.08.1 source notice

Changes: [1f6ca84](https://github.com/lee-lab-skku/wr-ppp/commit/1f6ca84).

### Changed

- Bind the TeX notice, the release-note fragment, and `GHOSTSCRIPT_PACKAGE` to Ghostscript 10.08.1 in `tlgs.windows` revision 81495, which fresh TinyTeX preparation installs since TeX Live published it on 2026-12-10.
  The referenced original source and Windows patch were added to TeX Live in revisions 81495 and 81496.

### Validation

- [Test and release run 50138098727](https://github.com/lee-lab-skku/wr-ppp/actions/runs/50138098727) on `c63eb89` missed the TinyTeX cache and stopped at TeX preparation, because the fresh installation carried revision 81495 instead of the reviewed 80216.
- Reviewed the new package on Linux: the `tlgs.windows` container from the current package database matched its recorded SHA512, and its `README.TEXLIVE` identifies Ghostscript 10.08.1.
  The upstream source archive matched Artifex's published SHA512 and the TeX Live copy byte for byte, and the Windows patch applied to it at zero fuzz across 42 files.
  The common suite passed, including the Ghostscript identity checks; Windows TeX preparation, packaging, and installer checks were not run locally.
- [Test and release run 50146007955](https://github.com/lee-lab-skku/wr-ppp/actions/runs/50146007955) on `1f6ca84` prepared TinyTeX with revision 81495 and passed packaging and installer checks.

## 2026-12-18 &mdash; Native administrator removal

Changes: [ee82d25](https://github.com/lee-lab-skku/wr-ppp/commit/ee82d25), merged in [#6](https://github.com/lee-lab-skku/wr-ppp/pull/6).

### Removed

- Remove the native administrator module, its CLI and GUI controls, and the Slack command loaders.
  Native setup registers only `wr-wr` and preserves unused configuration keys.
  Packaging excludes the administrator skill, notification scripts, and the roster's timezone dependency.

### Validation

- Tested the administrator removal in a Linux working tree based on `0f35f1e` with Python 3.13 and pypdf 6.18.0.
  The native suite passed with 12 Windows-specific skips, and the hidden Tk smoke check confirmed two tabs and individual report saving.
  The common suite passed with local HTTP sockets available.
  Native Windows, PowerShell, TinyTeX, packaged binaries, and installer checks remain untested for this change.

## 2026-12-03 &mdash; Shared editor KaTeX delivery and save transport

Changes: [0d95ddf](https://github.com/lee-lab-skku/wr-ppp/commit/0d95ddf), [21124a9](https://github.com/lee-lab-skku/wr-ppp/commit/21124a9), [0443126](https://github.com/lee-lab-skku/wr-ppp/commit/0443126), and [f085126](https://github.com/lee-lab-skku/wr-ppp/commit/f085126), merged in [#4](https://github.com/lee-lab-skku/wr-ppp/pull/4).

### Changed

- Have the shared editor's save button call the transport that the local editor server installs, replacing the publish shim kept for the retired Artifact HTML export.
  The native adapter, its form persistence, and its save callbacks are unchanged.

### Removed

- Stop bundling `report_editor/assets/KaTeX-LICENSE.txt` and its line in the runtime notice index, because the shared editor now loads KaTeX from cdnjs and the bundle contains no KaTeX styles or fonts.
  The portable and installed smoke checks still compare the project notices and the package-relative editor HTML with the selected checkout.

### Validation

- Tested the shared editor's handling of a late KaTeX stylesheet in Windows Edge 158 with Python 3.12.10, from a working tree based on `0443126`.
  A temporary copy of the editor page inserted the stylesheet by script and received it after a 1.5-second delay, so its load event followed the first render.
  The formula stayed as TeX source on `0443126` and rendered once the editor re-rendered on that event.
  `tests/check_editor_browser.py` passed all 26 checks, and `tests/check_preservation_browser.py` passed in ten of eleven runs.
  The other run hit that script's 90-second browser timeout, did not recur, and has no identified cause.
  The delayed-stylesheet page is not a repository test; other browsers, the Windows suite, and the portable and installer smoke runs were not exercised.

- Tested the shared editor and packaged-resource checker on Windows from a working tree based on `21124a9`.
  With only the KaTeX stylesheet blocked, Edge showed unstyled KaTeX output before the fix and TeX source afterward.
  The live Save check persisted a fresh title and rejected a no-op save callback even when the toolbar reported success.
  The PowerShell fixture accepted matching resources and rejected each missing or modified template or notice.
  Full portable and installer smoke runs still require built artifacts.

- Checked the KaTeX notice removal and the shared save-transport change on Linux (WSL2) with Python 3.13.11, in a working tree based on `0f65166`; no portable bundle or installer was built.
  The Windows suite passed 75 checks with 12 platform skips using pypdf 6.18.0 in a temporary environment, and the common suite passed.
  `tests/check_license_files.ps1` was run directly through Windows PowerShell 5.1 and PowerShell 7.6 against copied notices: matching files passed, and a modified or missing `NOTICE.txt` failed.
  Headless Chrome for Testing 159 confirmed that the cdnjs stylesheet styles rendered math and that its font loads, both from the editor file and through the local editor server.
  The shared-editor tests passed for both adapters, including a native form session, and the live browser check saved through the button and marked the page clean.
  The PyInstaller resource list, the generated runtime notice index, and the portable and installed smoke checks remain unexercised on Windows.

## 2026-10-04 &mdash; Review-issue notifications and junction check

Changes: [8d1feae](https://github.com/lee-lab-skku/wr-ppp/commit/8d1feae) and [d8ade9f](https://github.com/lee-lab-skku/wr-ppp/commit/d8ade9f).

### Added

- Expose `notify-issues` through the native CLI using the shared review-message renderer and preview-fingerprint approval, and include its launcher in packaged resources.
  Retain the existing `notify-held` command and GUI hold action for missing-report holds.

### Fixed

- Skip the mocked Windows junction fallback check on non-Windows hosts, matching the adjacent Windows link checks.

### Validation

- Verified the junction skip fix against `8d1feae`: on Linux Python 3.12.3 the original check reached the mocked symlink denial and failed; after the guard it skips with `Requires Windows junction semantics`.
  The Windows test suite on Linux now passes all 75 checks with 12 platform skips using pypdf 6.19.0.
  Actual Windows Python 3.11.7 executes and passes the guarded junction check and both notification CLI checks (3 checks, no skips).
  The native Windows full suite was not rerun for this test-only guard; its previously recorded environment limitations remain.

- Tested the uncommitted notification changes in this working tree on Linux with Python 3.12.3; no implementing commit or packaged artifact exists yet.
  The full common suite passed 168 checks after allowing its local HTTP test servers, and the final Slack-specific suite passed 22 checks with substituted transport and no Slack sends.
  The two affected Windows CLI notification checks passed with pypdf 6.19.0 in a temporary virtual environment.
  The broader Windows suite ran 75 checks with 11 skips and one error in the Windows junction fallback check because this host uses Linux link semantics.
  A follow-up used actual Windows Python 3.11.7 from the existing PlatformIO environment with temporary pypdf 6.19.0 over the WSL share: the junction fallback check and both notification CLI checks passed.
  Its full 75-check run did not pass (3 failures, 8 errors), with missing tkinter/tzdata and PowerShell command/output issues; this interpreter is not a complete native development environment.
  Real TeX builds and packaged/installed application checks were not run.

## 2026-09-26 &mdash; Release source notice

Changes: [e5e0146](https://github.com/lee-lab-skku/wr-ppp/commit/e5e0146).

### Changed

- Maintain release source-access directions in `RELEASE-NOTICE.md`, appended once after the selected changelog sections instead of repeated in each release entry.
  The installed `TeX-NOTICE.txt` remains the detailed source-reference document.

### Validation

- Release-notice extraction checks on 2026-09-26 used the working tree based on `b476cce` in WSL and native Windows Python 3.13.7; all 23 release tests passed on each platform.
  A preview using the repository changelog retained stable/RC/beta changes and included the Ghostscript notice once; no published release notes or tags were changed.

## 2026-09-26 &mdash; Source-preserving editor saves

Changes: [1514089](https://github.com/lee-lab-skku/wr-ppp/commit/1514089) and [1a797b6](https://github.com/lee-lab-skku/wr-ppp/commit/1a797b6).

### Fixed

- Preserve native figure identities, pair metadata, unsupported extra fields, and unchanged form text through the shared visual editor.
  Reject layouts the native form cannot represent instead of dropping or relocating content.
- Serialize revision-aware browser saves and reject stale GUI/browser writes under shared destination locks.
  Stage validated JSON and TeX together, retain JSON as the recovery source on partial publication, and identify delayed GUI updates by exact file fingerprints.
- Exercise browser behavior with isolated Chrome/Chromium/Edge profiles and make browser availability mandatory in the Windows release job.

### Validation

- Source-preservation implementation checks on 2026-09-26 used the uncommitted development tree based on `68479f8`, not a packaged release.
  The WSL common suite passed 156 tests; the 16 preservation checks also passed after the final conservative list-boundary refinement.
  Node save-ordering and inline-rendering checks and geometry validation passed.
- Native Windows Python 3.13.7 passed 65 backend regression tests from a temporary local source copy, with the pinned `pypdf` and `tzdata` requirements isolated for testing.
  An earlier run directly from the WSL UNC share failed one canonical-link test; the local Windows copy resolved that environment limitation.
  Three actual Tk GUI checks passed for extra-field retention, unsaved form conflicts, and delayed browser callbacks.
- Windows Edge passed all 21 existing browser checks and the live source-backed editor check, including active-input saving, undo/redo, exported source metadata, and exact saved-source comparison.
  Test profiles are isolated to avoid interference from an existing browser session.
- Docker XeLaTeX built the original, unchanged round trip, and title/cell-edited template as two-page A4 PDFs without unresolved-reference or duplicate-label warnings.
  The original and unchanged round trip had identical extracted text and rendered page images; both edited pages were visually inspected.
  Native TeX, installer packaging, installed-application checks, and macOS execution were not rerun for this change.

## 2026-09-24 &mdash; Shared execution-record parser

Changes: [2db5dab](https://github.com/lee-lab-skku/wr-ppp/commit/2db5dab).

### Changed

- Read execution history through the shared `admin_records` parser, using named fields and validating all records before opening the final PDF.
  Preserve the v1 TSV format, optional cumulative history, and untrusted-history review behavior; include parsing diagnostics in the history issue.

### Validation

- Tested the uncommitted parser changes in WSL/Linux: the common suite passed 138 tests; the parser suite then passed all 6 tests after adding a source-filename compatibility case.
- Ran `windows/tests/test_native.py` with Python 3.13 and the pinned Windows requirements: 62 tests passed, including malformed-history rejection before PDF access and native bundle-to-Slack compatibility; 2 Windows-only tests skipped, and the junction fallback test failed because this host is Linux.
  Native Windows, PyInstaller packaging, real TeX compilation, and macOS execution were not tested.

## 2026-09-23 &mdash; Windows distribution notices and source references

Changes: [57be8ab](https://github.com/lee-lab-skku/wr-ppp/commit/57be8ab), [127f313](https://github.com/lee-lab-skku/wr-ppp/commit/127f313), [4266ed1](https://github.com/lee-lab-skku/wr-ppp/commit/4266ed1), and [cf140f7](https://github.com/lee-lab-skku/wr-ppp/commit/cf140f7a7cded729d27bf8eb00db0b087df523da).

### Fixed

- Collect the canonical project license and notice plus the KaTeX license in PyInstaller resources; retain the upstream KaTeX text inside editor HTML for source, local-server, and standalone-export use.
- Compare full legal resources and attributed editor HTML with the selected checkout in portable and installed smoke tests, with missing-file and changed-content regression cases.
- Collect the selected Python installation and package licenses, actual PyInstaller runtime-hook attribution, and native payload hashes; verify the generated inventory after packaging and installation.
- Prepare TeX packages and named legal/readme documents from one resolved mirror, updating existing packages before installation; retain checksum-matched notices with the dependency cache without enabling full documentation installation.
  Reject mismatched repository content before downloading documentation archives, reporting the selected mirror, package revisions, and differing hashes.
- Sanitize offline portable bundles as well as installers, preserve collected notices, and identify TeX packaging modifications in the distributed notice.
- Include Ghostscript 10.08.0 source/Windows-patch locations, hashes, historical retrieval and patch instructions in the distributed TeX notice, with source directions in release notes and a package-identity check to reject stale references.
  Preserve the canonical notice with LF line endings for byte comparisons across Windows and WSL.

### Validation

- Working-tree notice changes on Linux: five shared-editor tests passed, covering both HTTP adapters and standalone HTML export; geometry, inline rendering, upstream license byte comparison, and whitespace checks passed.
  Chrome/Chromium and native Windows PowerShell were unavailable, so browser and PowerShell checks skipped execution; no new portable bundle or installer was built.
- Runtime/TeX notice implementation on Linux: all 129 common regression tests passed, followed by all 15 collector/sanitizer tests after the final preservation adjustment.
  Checksum-verified UnFonts core/extra documentation archives exercised the real archive layout and selective extraction without installation or network access.
  Python/spec syntax, PowerShell ASCII source, and whitespace checks passed; five native PowerShell tests skipped, and Windows packaging/installation remains untested.
- Repository alignment changes on Linux: all 16 collector/sanitizer tests passed, including rejection of a late package mismatch before any documentation archive download.
  Six native PowerShell tests skipped locally, including the new orchestration check for shared mirror selection, update ordering, and stopping on resolution/update failures.
- [CI run 35839416523](https://github.com/lee-lab-skku/wr-ppp/actions/runs/35839416523) passed for `4266ed1`, including Windows packaging, portable/installed checks and uninstallation; the user also confirmed report builds from the installed artifact.
- Ghostscript source-reference changes on Linux: all 18 collector/sanitizer tests passed, including rejection of changed package revisions/checksums with an otherwise intact prepared inventory.
  The installed artifact matches the reviewed package identity; source hashes and inclusion of both source directions in a temporary release-note preview passed.
  The upstream Windows patch passed a zero-fuzz dry run against 41 source files; native Ghostscript compilation, historical Subversion retrieval and a new Windows installer build were not run.

## 2026-09-21 &mdash; Documentation consolidation and figure compatibility

Changes: [2177d35](https://github.com/lee-lab-skku/wr-ppp/commit/2177d35), [daf9985](https://github.com/lee-lab-skku/wr-ppp/commit/daf9985), and [b7c64d7](https://github.com/lee-lab-skku/wr-ppp/commit/b7c64d7).

### Changed

- Consolidate user guidance, contributor procedures, and internal history into English README, CONTRIBUTING, and CHANGELOG documents with one sentence per source line; retain historical validation scope and limitations here rather than in separate validation documents.
- Stage available local images from shared report figure commands while leaving unavailable or excluded linked images to the shared style's placeholder rendering, including pairs with only one available image.

### Validation

- Report-figure staging, 2026-09-21: four focused tests passed on native Windows Python 3.13.7 with pypdf 6.18.0, covering referenced assets, missing single/paired images, and source preservation.
  Native Windows TeX Live 2026 produced a one-page PDF with two expected placeholders from a source containing a missing single image and a pair with one available image.
  A missing raw `\includegraphics` file still produced a LaTeX error.
  These checks exercised the figure-staging change recorded in [b7c64d7](https://github.com/lee-lab-skku/wr-ppp/commit/b7c64d7), not a rebuilt installer; GUI and packaged application checks were not rerun.

## 2026-09-21 &mdash; Shared editor and source entry points

Changes: [b82dfac](https://github.com/lee-lab-skku/wr-ppp/commit/b82dfac) and [91b01be](https://github.com/lee-lab-skku/wr-ppp/commit/91b01be).

### Changed

- Move browser transport and editor assets into the common package while keeping the native form model, persistence callbacks, GUI, and PDF workflow in the Windows application.
- Collect shared resources through the PyInstaller repository import root and prepare source import paths at launch and test entry points instead of during `wr` package import.

### Validation

- Shared-editor change: 111 common tests passed, including HTTP save checks for both the TeX and native form adapters; a shared-editor output compiled through Docker to a one-page PDF.
- Entry-point follow-up: 114 common tests passed, then the converted importer regression passed as an individual unittest case.
- HTML and core conversion implementations were checked against their previous sources; geometry, inline rendering, skill metadata, and local documentation links passed their checks.
- WSL mirrored mode: a Windows PowerShell HTTP client loaded the WSL-hosted editor (200) and saved edited TeX into WSL (204), leaving the original source unchanged.
- Browser interaction, the native Windows GUI, and the rebuilt Windows installer were not exercised for these changes; adapter tests on WSL do not certify those native paths.

## 2026-09-15 &mdash; Tag-driven installer validation

Record source: [a4f507f / VALIDATION.md](https://github.com/lee-lab-skku/wr-ppp/blob/a4f507f843af9566cbb19e8146f9e89adb90d782/windows/VALIDATION.md).
The original record did not identify the exact tested commit or a CI run.

### Added

- Validate the tag-driven Windows installer pipeline, including offline operation and installation/uninstallation checks.

### Validation

The scripts used by the tag-push workflow were tested on Windows 11 x64 with PowerShell 5.1 and CPython 3.13.7.

- Passed 58 Windows tests and 19 common tests; skipped 31 POSIX-only tests on Windows.
- Used real PowerShell processes to verify selection of the triggering tag when multiple tags exist and rejection of dirty checkouts.
- Passed 95 common/POSIX tests on WSL Ubuntu 24.04 using a source copy that preserved symbolic links and executable permissions.
- Validated GitHub Actions workflow syntax with actionlint 1.7.12.
- Installed required packages in a fresh project-local TinyTeX and built Korean reports and administrator draft/final bundles.
- Generated the offline installer and SHA256 using checksum-verified Inno Setup 6.7.3; the local development installer was 489,314,308 bytes.
- Built the English template PDF using only the sanitized portable executable and bundled TeX, and passed hidden GUI and resource self-checks.
- Performed an unattended installation into a path containing spaces on a machine without an existing installation, and verified version and per-user uninstall registration.
  Built a Korean PDF and ran hidden GUI self-checks with development Python/TeX excluded from PATH, then verified that uninstall removed the application and registration while preserving user configuration and PDFs.
- Tested release metadata, checksums, prerelease settings, draft retry after an upload failure, and preservation of published assets with GitHub transport substituted.

Actual hosted Linux/macOS/Windows runners and Release publication remained to be checked after a tag push.
This validation did not change the repository version or create or push a release tag.

## 2026-09-15 &mdash; PowerShell launcher refactor

Record source: [a4f507f / VALIDATION.md](https://github.com/lee-lab-skku/wr-ppp/blob/a4f507f843af9566cbb19e8146f9e89adb90d782/windows/VALIDATION.md).
The original record did not identify the exact tested commit or a CI run.

### Changed

- Exercise native PowerShell launchers and packaging boundaries while preserving configuration, argument handling, and publication contracts.

### Validation

These results describe the PowerShell refactor at that time, separately from the earlier implementation.
Environment: Windows 11 x64, Windows PowerShell 5.1, CPython 3.13.7, pypdf 6.18.0, and PyInstaller 6.21.0.

- Passed 57 Windows tests: 55 application-logic tests and two real PowerShell process tests.
- Passed nine common Slack tests; POSIX-only classes and modules were explicitly skipped on Windows.
- Passed 85 common/POSIX tests on WSL Ubuntu 24.04.
  Used an equivalent source copy with Git's symbolic-link modes and executable permissions, rather than Windows Git's plain-file link substitutes.
- Checked PowerShell invocation from another working directory, Korean/space/bracket/ampersand paths, repeat installation, preservation of non-Windows virtual environments, empty arguments, quotes, trailing backslashes, UNC strings, and preservation of `WR_CONFIG` and exit codes.
- Checked configuration preflight, repair of invalid saved paths, skill-alias deduplication, protection of concurrent user changes, publication locks, source revalidation after waiting, and detection of interruption between PDF and record replacement.
- Used the existing `C:\texlive\2026` installation to build the two-page English template, a one-page Korean form report, and administrator draft/final bundles.
  Rendered both template pages, the Korean form report, and the bundle cover to PNG for inspection.
- Built a two-page A4 PDF with Windows Docker's `danteev/texlive:latest`, using the same template, style, and metadata.
  The build disabled networking and used a read-only source mount and temporary working storage.
- Checked input and saving in a hidden Tk GUI, GUI/CLI executable packaging, executable self-checks, and the bundled version file.

Project-local TinyTeX and Inno Setup were unavailable for this pass, so fresh TinyTeX installation, `-IncludeTeX` offline operation, and installer creation, installation, and uninstallation were not revalidated.
TinyTeX is not included with Python itself; offline installers bundle a separately prepared TeX distribution.
PowerShell 7, real UNC/NAS access and ACLs, macOS, external AI service link discovery, and real Slack delivery were not tested.
Docker Desktop integration was disabled for the WSL distribution, so this pass did not run an actual Docker build inside that distribution.

## 2026-09-15 &mdash; Distribution cleanup review

Record source: [a4f507f / RELEASE-CHECKS.md](https://github.com/lee-lab-skku/wr-ppp/blob/a4f507f843af9566cbb19e8146f9e89adb90d782/windows/RELEASE-CHECKS.md).
The original record did not identify the exact tested commit or a CI run.

### Changed

- Remove development-machine traces from distribution resources and review tracked and bundled artifacts.

### Validation

- Reviewed tracked files and new source files for developer profile names, personal email addresses, private keys, common access-token formats and Slack webhook URLs.
  No real credentials or personal profile data were detected in the source candidate set.
  Webhook URLs in tests are explicit dummy values.
- Local configuration, Python environments, report output, temporary files, build tools, executables and signing keys are excluded from Git.
- Removed generated TinyTeX logs, font caches and unused non-XeTeX format dumps.
  Removed developer paths from generated comments and made font directories relative to the bundled font configuration.
- Scanned the distribution, including decompressed gzip format data, for the developer profile/email and common credential patterns.
  No remaining matches were detected after cleanup.
  This is a targeted privacy check, not a guarantee against every possible secret or third-party binary issue.
- The earlier record recommended a GitHub noreply author/committer email for release commits; current commit attribution follows the repository contribution policy.

## 2026-09-14 &mdash; Initial installer validation

Record source: [a4f507f / VALIDATION.md](https://github.com/lee-lab-skku/wr-ppp/blob/a4f507f843af9566cbb19e8146f9e89adb90d782/windows/VALIDATION.md).
The original record did not identify the exact tested commit or a CI run.

### Added

- Package and exercise the earlier native installer; the artifact filename below is historical evidence, not a Windows version policy.

### Validation

- Generated `WeeklyReport-0.1.0-Setup.exe` with Inno Setup 6.7.3: 527,593,901 bytes.
  A SHA256 file was also generated.
- Rebuilt the PyInstaller distribution from the source available at the time.
  Passed 46 Windows unit tests.
- Installed successfully for the current user at the time.
  Verified the desktop shortcut target, Start menu shortcut, uninstaller, and Windows uninstall registration.
- Used the installed executable's self-check to verify GUI creation, PDF library loading, and template resource loading.
- Generated an actual PDF using the installed executable and bundled TinyTeX with development Python/TeX excluded from PATH.
- Left the installation on the validation PC at the time.
  Other PCs, uninstallation, and code signing were not tested.

## Undated &mdash; Earlier native implementation

Record source: [a4f507f / VALIDATION.md](https://github.com/lee-lab-skku/wr-ppp/blob/a4f507f843af9566cbb19e8146f9e89adb90d782/windows/VALIDATION.md).
The original record did not identify the exact tested commit or a CI run.
Its execution date was not recorded; no date or repository release has been inferred.

### Added

- Exercise native report creation, administrator workflows, GUI persistence, and portable distribution.

### Validation

Validation environment: Windows 11 x64, Python 3.14.7 (MinGW), PyInstaller 6.21.0, pypdf 6.18.0, and Windows TinyTeX/TeX Live 2026.

#### Verified Scope

- Automated Windows module checks covered reporting weeks across month/year boundaries, plain-text escaping and `$...$`/`$$...$$` math preservation, PDF inspection and encrypted-file rejection, path boundaries, serial numbers, output preservation on failure, member configuration, candidate selection, complete-page and page-size preservation, history hashes, draft/final separation, approval invalidation after source content or timestamp changes, storage conflicts, skill installation conflicts and rollback, and Slack deduplication.
- Passed eight common Slack tests with substituted transport and no real delivery.
- Skipped 26 POSIX shell tests on Windows.
  The shell implementation was unchanged, and this did not replace Linux/macOS execution checks.
- Checked Tk report-form creation, Korean input, and report-data saving.
- Created PyInstaller GUI/CLI executables and ran hidden GUI, PDF library, and template-loading self-checks.
- Checked the runtime environment and generated a Korean PDF using only the offline distribution's `WeeklyReportCLI.exe` and bundled `tex` directory, with development Python, MSYS, and existing TeX excluded from PATH.
- Built the English `template.tex` with native Windows XeLaTeX: two pages.
- Built a form-generated report containing Korean text, special characters, a table, and a PNG figure: one page.
- Built an administrator cover and combined source PDFs, displayed prior-week history and current missing submissions, and exercised draft &rightarrow; review record &rightarrow; final generation.
- Rendered the PDF pages to PNG to inspect text, tables, figures, and the bundle cover.

#### Unverified Scope

- Real NAS connectivity, ACLs, and concurrent user access.
- Real Slack delivery and external AI service skill discovery.
- Other Windows PCs, Windows ARM, and code signing.
- Arbitrary user LaTeX extensions and custom build stages involving BibTeX/Biber or user latexmk configuration.

Native builds used temporary copies and disabled shell escape, without providing Docker's OS or network isolation.
The Docker path remained available.
Existing skill policies for evidence assessment and writing were preserved, and no AI API was embedded in the application.

The actual-build checks are in `tests/real_build.py`, with visual-inspection support in `tests/render_qa.py`.
Generated validation reports are explicit test fixtures, not research results.

## Undated &mdash; Earlier release checks

Record source: [a4f507f / RELEASE-CHECKS.md](https://github.com/lee-lab-skku/wr-ppp/blob/a4f507f843af9566cbb19e8146f9e89adb90d782/windows/RELEASE-CHECKS.md).
The original record did not identify the exact tested commit or a CI run.
Its execution date was not recorded; no date or repository release has been inferred.

### Changed

- Check the sanitized distribution and installer on the development machine.

### Validation

- Windows native tests: 46 passed.
- Common tests: 8 passed; 26 POSIX-only tests skipped on Windows.
- The Slack manifest fixture explicitly uses UTF-8 so tests work with the Windows locale.
- The sanitized distribution generated a Korean PDF successfully with development Python/TeX excluded from PATH.
- Installer and shortcuts were tested on the development Windows PC.
  A separate clean PC, Windows ARM and uninstallation remain untested; the installer is unsigned.
