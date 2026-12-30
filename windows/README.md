# Windows Native Edition

The native Windows application runs without Docker, WSL, or Bash.
It supplements the existing Linux/macOS scripts and shared report template.

## Install the Application

Download and run `WeeklyReport-<version>-Setup.exe` from a GitHub Release that includes a Windows installer.
Keep the desktop shortcut option selected and launch **Weekly Report** after installation.
Python and TinyTeX are included, so no separate installation is required.
The installer supports Windows 10/11 x64 and installs for the current user.
Uninstall through Windows Settings; user configuration and authored reports are preserved.
The installer is not currently code-signed.
The installation's `_internal` directory contains the project's `LICENSE.txt` and `NOTICE.txt`.
Additional runtime notices are indexed in `_internal/licenses/README.txt`.
The bundled TeX changes and package notices are described in `tex/README.WeeklyReport.txt` and `tex/tlpkg/wr-licenses/README.txt`.
`tex/README.WeeklyReport.txt` also identifies the bundled Ghostscript's original source, Windows patch, checksums, and retrieval/application instructions; its repository copy is [TeX-NOTICE.txt](TeX-NOTICE.txt).

## Run from Source

Use Windows PowerShell 5.1 or newer, or PowerShell 7, and native Windows Python 3.11 or newer with Tcl/Tk, pip, and venv.
Run these commands from the repository root:

```powershell
.\Windows-Setup.ps1
.\windows\install-tex.ps1
.\Start-Weekly-Report.ps1
```

If the Python launcher is unavailable, specify an interpreter with `Windows-Setup.ps1 -Python 'C:\Python313\python.exe'`.
Setup creates or reuses the repository's `.venv` and finishes without interactive prompts.
If you already have a source checkout, run `.\.venv\Scripts\python.exe -m pip install -r .\windows\requirements.txt` once to add the WebView2 bindings.
The integrated preview requires the Microsoft Edge WebView2 Runtime. If it is unavailable, **작성** (Write), saving and PDF generation remain available.
An existing non-Windows virtual environment is preserved and reported as an error; rename it before retrying.
TinyTeX is a separate TeX distribution, not a package included with Python.
`install-tex.ps1` installs it under the project's `.runtime/TinyTeX`.
Source-only setup keeps TinyTeX's optional documentation/source settings; redistribution preparation is performed separately when packaging the application.
If Windows TeX Live is already installed, skip this step and select its `bin/windows` directory in the application settings.
Setup does not change the system PATH or other TeX installations.

The former `Windows-Setup.cmd` and `Start-Weekly-Report.cmd` launchers have been removed.
Source users should use the corresponding `.ps1` files.
The installed executable and desktop shortcut run directly without these PowerShell launchers.
If execution policy blocks a script, use `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Windows-Setup.ps1` for that invocation only.

`Start-Weekly-Report.ps1` uses the repository's virtual environment and opens the GUI when called without arguments.
Arguments are passed to the Python CLI, preserving its exit code and stdout/stderr.
The launcher also works through an absolute path from another working directory; relative input paths remain relative to the caller's directory.
An existing `WR_CONFIG` environment variable is preserved.

## Write a Report

Use the left navigation to switch between **보고서 작성** (Write) and **설정** (Settings).
The top bar switches between **작성** (Write), **분할** (Split, the default) and **미리보기** (Preview). It also provides **저장** (Save) and **PDF 생성** (Generate PDF).
On the Settings screen, **설정 저장** saves the configuration.

### Integrated A4 preview

Write on the left and review the A4 sheets on the right. Drag the divider to resize the panes.
Collapse **기본 정보** with **접기** for more space and use the formatting buttons for headings, bold, italics, lists and math.
The preview refreshes about 300 ms after typing stops. It reads the current form in memory without saving files, starting a server or running TeX.
In a new report or a `.wr.json` form, click the title, author, team, abstract or a section's body on the A4 sheet to edit it directly.
The input contains the original Markdown for that section, even if it spans several pages. Changes appear in the native form as you type.
Click **완료**, click outside the editor or press Ctrl+Enter to finish. Press Esc or **취소** to restore the text from when you opened the editor.
Click a section's heading bar to jump to its native writing tab, returning to Split if needed.
Use **−**, **+** or **폭 맞춤** (Fit width) to change the scale. The estimated page count turns red above two pages.
Check the actual page count and layout in the generated PDF, especially when using custom Markdown styles.

Use the **그림** menu above the sheet to add figures or open the attachment list.
Drag a figure onto a highlighted line between sections or figures to move it. Hold it near the top or bottom edge to scroll between pages.
Drop it onto the left or right half of another single figure to place them side by side. Drag either member back to a line to separate them.
Drag the bottom handle of a single figure to change its height (15–120 mm). Pairs use a fixed height of 35 mm and retain each original height when split.
Click a figure to edit its caption or move an existing pair together. To undo or redo a placement, use **그림** or Ctrl+Z / Ctrl+Y with the A4 sheet focused.
Use **저장** to keep text and layout edits. Adding a new image also saves the form.

The preview displays local PNG and JPEG figures up to a combined 12 MiB per refresh. PDF figures and unavailable or oversized images use placeholders.
When editing an existing `.tex` file, the A4 sheet is read-only. Edit the source in the LaTeX tab. For unsupported layouts, use **PDF 생성**.

### Appearance

In **설정 → 화면 테마**, choose **라이트** or **다크**. The change applies immediately and persists on this PC.
It covers the writer, AI pane, A4 workspace and editing popups. Paper and exported PDFs retain their print colors.

### AI writing assistant

Open **설정 → AI 계정 관리** or use **계정 관리** in the **✦ AI 작성** pane. A new installation selects **ChatGPT**. A saved preference takes priority.
Choose a provider, select a model and click **기본 AI로 사용**. The app saves the last provider and its model choices in local settings.
Opening the pane checks the selected connection and model list without sending report text. Requests never switch providers automatically.

#### Connect without a CLI

- **ChatGPT** uses [Sign in with ChatGPT for open-source apps](https://developers.openai.com/siwc/token-sharing-open-source).
  Click **Continue with ChatGPT**, finish sign-in and approve use of your plan in your system browser, then return to Weekly Report.
  The browser redirects to a temporary listener at `127.0.0.1` on this PC. This flow has its own login and cannot import existing ChatGPT conversations.
  Eligible requests consume your ChatGPT plan allowance or credits. Review limits under [사용량 관리](https://chatgpt.com/settings/usage).
  Account and workspace eligibility can vary. A sign-in without plan permission leaves drafting disabled for that connection.
  Select a saved account or **다른 계정 추가** to switch accounts. **로그아웃** attempts to revoke the session and clears local tokens for the selected account.
  The registration and its account label remain for future sign-ins. If revocation fails, disconnect the app in ChatGPT settings.
- **OpenAI API** and **Claude API** use your own API key, with separate API billing. Enter the key in the masked field and click **키 등록**.
  The app verifies model-list access before saving or replacing the key. **키 삭제** removes the local copy. Revoke a key in the provider's console.
  Each registration has its own ID. If another window replaces the key, the current window blocks the request.
  Open **AI 계정 관리** to confirm the change before sending again.
  If you saved a key with an earlier development build that omitted this ID, use **키 변경** to register it once more.

The app protects direct login records and API keys with Windows user-scoped DPAPI under `%LOCALAPPDATA%\WeeklyReport\credentials`.
Source and packaged builds share this Windows user's credential store. Report files, chat history and app settings contain no authentication tokens or keys.
For direct connections, **자동** selects the first model shown in the list. The ChatGPT picker follows the account catalog. API key pickers prioritize smaller writing models.

#### Optional CLI connections

You can also select an installed [Codex CLI](https://developers.openai.com/codex/app-server/) or [Claude Code CLI](https://code.claude.com/docs/en/headless).
The CLIs are separate from the Windows package. Sign in through the CLI before using these options.
On Windows, the app looks for the native executables on PATH, the native binary in the npm Codex install, or Claude Code in `~/.local/bin`.
The tested versions are Codex 0.163.0 and Claude Code 2.1.235. Other CLI versions may lack required options.
Use **연결 정보** to see the authentication method reported by the CLI and refresh model choices after changing accounts.
You can also check in PowerShell with `codex login status` or `claude auth status`. API credentials configured for the CLI can affect billing.

- **Codex** lists the signed-in account's available text models. **자동** follows its current default. A specific choice is rechecked before sending.
- **Claude Code** offers the CLI default and [model aliases](https://code.claude.com/docs/en/model-config). Available versions and permissions depend on the CLI and account.

#### Review and apply a suggestion

1. Select a phrase in the writing area or an A4 body editor and press Ctrl+K. Or open the assistant and choose **선택 영역**, **현재 항목**, **보고서 전체**, or **질문만**.
2. Choose a service and **모델**. Type a question or use a quick prompt. The summary, two-page and figure prompts select the whole form. **내용 확인** previews the materials and final request before submission.
3. Click **전송** or press Ctrl+Enter to send. The pane displays the current step, elapsed time and incoming response. You can continue editing, hide the pane or click **중지** to cancel.
4. Review **원문** and **제안**. Choose **적용** or **전체 적용** to update the form and the A4 sheet, **거절** to discard the suggestion, or **다시 요청** to revise the prompt. The assistant checks the target for intervening edits. Use **AI 수정 되돌리기** to undo the last accepted change, and **저장** to save the report.

In whole-report mode the request includes text fields, figure descriptions, sizes and placements, and attached table contents. It omits image bytes and attachment paths.
Proposals can rearrange or pair figures and revise captions and existing table cells. AI length suggestions use the preview estimate. Check the final PDF.
In source mode **LaTeX 검토** sends the current source as text for advice only.
Use **＋ 참고 보고서** to include an earlier report. This reads text from a selected `.wr.json`, PDF, Markdown, text or LaTeX file. Remove it to stop including it in later requests.

Check **이전 대화 포함** to include up to four previous question and answer pairs for the same provider and scope.
For OpenAI API and Claude API, only exchanges from the same key registration are eligible, including after restarting with saved history.
Conversations are kept in memory by default.
Use **•••** to customize writing guidelines and optionally save the latest 40 exchanges for each report in plain text under `.runtime/ai-chat` in the application state directory.
This history is separate from the report. **현재 대화 지우기** removes the current report's local conversation. Provider retention policies apply separately.

### Saving and attachments

Enter the title, author, project, abstract, and PPP content in the report form.
You can add figures and CSV tables.
Choose whether each figure appears after the abstract, Progress, Problems, or Plans.
Figures saved by earlier versions without position information appear after Plans.
Saving creates `.wr.json` data and generated `.wr.tex` source.
Adding a figure saves the form and copies the original into the report's relative `figures` directory.
If an image referenced by `\ReportFigure` or `\ReportFigurePair` is unavailable, the shared template renders a placeholder with its expected path, as in the Docker workflow.
This does not make missing files in raw `\includegraphics` commands optional.
Use a separate directory for each report; its name determines the PDF filename.

### Optional browser editor

The **브라우저 편집기** button saves the current form and opens the full visual editor in the default browser.
Select **도움말** (Help) for block placement and keyboard shortcuts.
On narrow screens the block palette moves above the report, and you can scroll the A4 sheet horizontally.
Text edits immediately affect the displayed height and are saved to `.wr.json` and `.wr.tex` after approximately 300 ms.
Add images by dropping or selecting them, adjust a single figure's height from 15 to 120 mm, or place two figures side by side.
Original images are stored in the report's `figures` directory.
Keep the application running while using the browser editor.
Existing figure IDs, pair membership, per-position order, tables, and additional saved fields survive a browser round trip.
The native form supports figures after complete sections; unsupported placements and manual page breaks are refused rather than dropped.
The save button waits for pending changes, and unsaved active text is included in the close warning.
If browser, form, or external edits conflict, keep the unsaved text and reopen the form to reconcile it; a stale writer does not overwrite the newer file.
Both outputs are validated and staged before publication.
If JSON saves but derived TeX replacement fails, reopen the `.wr.json` form and save it to regenerate `.wr.tex`.
A crash may leave a sibling `.editor-lock` directory; remove it only after verifying that no editor still owns the report.
The interface currently uses Korean labels; the English control names in this guide describe their functions.

The HTML editing interface is shared with the [Docker workflow's visual editor](../README.md#visual-editing).
The native form, file saving, and PDF generation remain available, and browser edits use the existing Windows report files.
Line and page breaks may differ between the browser preview and the generated PDF; inspect the final PDF.
The preview renders mathematics with KaTeX loaded from cdnjs; without network access it shows the TeX source instead, while editing, saving, and PDF generation still work offline.

### Formatting and source editing

Use `$a+b$` for inline mathematics and `$$E=mc^2$$` for display mathematics.
Characters such as `%`, `&`, and `_` outside math are handled automatically.
Unclosed math expressions and file or document manipulation commands are rejected when saving.

The abstract and PPP input fields support Markdown.
`## Heading` creates an unnumbered heading, `- Item` a bulleted list, and `1. Item` a numbered list.
`**bold**`, `*italic*`, `` `code` ``, and `[label](https://example.com)` are converted to their LaTeX equivalents.
Use **LaTeX 변환** to inspect the result in the LaTeX tab.
The same conversion runs when saving or building a PDF.
Raw LaTeX entered into Markdown fields is treated as text.

Markdown heading numbers are not generated automatically; only numbers explicitly entered, such as `# 1.1 Heading`, are shown.
By default, `<style>...</style>` blocks are removed and the shared LaTeX template styling is used.
Enable **Allow user Markdown styles (unlock)** in settings to convert a supported subset of CSS into LaTeX settings.
Supported properties cover A4 margins in `@page`, body font size and line spacing, heading size/spacing/margins for `h1` through `h3`, paragraph spacing, and size/spacing/cell padding for `table`, `th`, and `td`.
Pipe tables are converted regardless of the style-lock setting.
Markdown image paths do not import files automatically; the generated output marks them as requiring attachment.
Use **Add figure** to select the actual files.

The native formatting buttons insert Markdown into the current section. Select text before applying inline formatting or place the cursor where you want to type.
Formatting stays in the report data and is converted with the shared LaTeX template.

Open an existing `.tex` file in source-editing mode to preserve its comments and custom code.
Arbitrary LaTeX is not converted back into form fields, and form values are not applied in source-editing mode.
The form allows figure-position selection and places tables after the PPP sections.
Use source-editing mode for more flexible placement.

The application supports report dates, serial numbers, and saving the PDF in the current directory.
Leave **일련번호** (serial number) empty to use the number recorded for the week or the next one.
The first report in a PDF output folder or in a new year asks for its number once: enter it in that field and generate the PDF again.
The number is then recorded in the output folder's `.wr-serials.tsv` and the field is cleared.
[Report Numbers](../docs/report-workflow/report-numbers.md) describes the record, which the Bash builds share, and how to correct it.
Reports longer than two pages produce a warning; content and pages are not truncated.
Form-generated Windows sources include `kotex`; existing sources do not receive packages automatically.

## Moving Administrator Work to Bash

The native Windows application now supports individual reports only.
For weekly bundles and Slack notices, use [administrator setup](../docs/setup.md#administrator-mode) in a Linux, macOS, or WSL checkout with Docker.
Use the administrator commands in that checkout's `skills/admin-wr/references/rollup-workflow.md`.
The application ignores old administrator settings and leaves member records, PDFs, and webhook files in place.

Configure the output and metadata paths as seen from that environment.
If reusing earlier records, keep member IDs and PDF filenames stable and translate storage and search paths in a copy of the manager manifest.
Verify historical PDF hashes before relying on those records.
Update Windows registration commands to omit `--admin` and register `admin-wr` in the Bash environment separately.

## CLI and AI Workflows

```powershell
.\Start-Weekly-Report.ps1 setup --pdf-output C:\Reports --tex-bin C:\texlive\2026\bin\windows
.\Start-Weekly-Report.ps1 preflight
.\Start-Weekly-Report.ps1 report-build C:\Sources\W1\main.tex --date 2026-09-04 --serial 17 --here
.\Start-Weekly-Report.ps1 test
.\Start-Weekly-Report.ps1 report-metadata --date 2026-09-04
```

External AI agents assist with writing and evidence review under the `wr-wr` skill policies.
Register the writing skill through **Register AI skills** in settings or `install-skills --services agents,claude,antigravity`.
Registration tries symbolic links first and falls back to Windows junctions when permissions prevent them, so Developer Mode is not required.
Conflicting entries are preserved by default.
`--replace-existing` backs up and replaces only files or links; ordinary directories are never replaced.
If installation fails, link changes are rolled back.

### Use AI Skills in VS Code

For a source checkout opened in VS Code, first run `Windows-Setup.ps1` to prepare `.venv` and confirm that `Start-Weekly-Report.ps1 preflight` succeeds.
Then register the writing skill in the user directories for your chosen agents.

Run the interactive registration program from the cloned repository and select `1. Codex` or `2. Claude`.
It links `wr-wr` into the selected agent's user skill directory and leaves other agent directories unchanged.
No additional dependencies are required.

```powershell
python .\windows\register_skills.py
```

If several Python commands are available, you can also use `py .\windows\register_skills.py`.
The links point to the repository's canonical writing skill, so updating that checkout with `git pull` also updates the linked skill.

To register multiple agents at once, use the existing CLI:

```powershell
.\Windows-Setup.ps1
.\Start-Weekly-Report.ps1 preflight
.\Start-Weekly-Report.ps1 install-skills --services agents,claude
```

For an installed application, pass the same subcommands to `WeeklyReportCLI.exe` in the installation directory.
Restart the VS Code AI extension after registration so it reloads the writing skill.
The writing skill resolves the installed `SKILL.md` link to locate its resource root.
It uses `Start-Weekly-Report.ps1` for source checkouts and `WeeklyReportCLI.exe` beside `_internal` for packaged installations.
Use only the native commands in this guide when working in Windows.

`codex`, `gemini`, and `copilot` are aliases for `agents`; identical destinations are installed only once.
Rollback preserves entries changed by the user during registration and reports any backup it could not restore.

## Runtime and Storage Differences

- Source checkouts use `.windows-config.json` and do not execute or overwrite Bash `.local-config`.
  Packaged applications store configuration in `%LOCALAPPDATA%/WeeklyReport/config.json`.
  Set `WR_CONFIG` to select a test configuration path.
- XeLaTeX runs up to five times until references stabilize, without `latexmk` or Perl.
  Custom build stages such as BibTeX or Biber are not run automatically.
- Builds use temporary copies with shell escape disabled.
  This does not provide Docker's OS or network isolation.
  Use the Docker workflow for untrusted sources that require those isolation guarantees.
- A failed build preserves the existing PDF.
  Local PDF cleanup occurs only after the new output has been validated and saved.

Git release auto-updates are available only in the Linux/macOS Bash workflow.
Update Windows source checkouts through Git and installed applications through a new installer.

## Development and Change History

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, internal architecture, validation, and packaging procedures.
[CHANGELOG.md](CHANGELOG.md) records internal Windows changes and their validation evidence.
The [root README](../README.md) owns shared report policy and Docker usage; the [root changelog](../CHANGELOG.md) owns repository versions and user-visible release changes.
