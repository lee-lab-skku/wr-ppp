"""WebView2 child control driven by Tk's Windows message loop."""
from __future__ import annotations

import ctypes
import json
from pathlib import Path
import queue
import time
import tkinter as tk

from report_editor import TEMPLATE
from report_editor.server import _inject_state
from . import core, via


def preview_html():
    """Load the shared renderer with a blank document and no browser save bridge."""
    html = _inject_state(TEMPLATE.read_text(encoding='utf-8'), {'flow': []})
    policy = ("default-src 'none'; script-src 'unsafe-inline' https://cdnjs.cloudflare.com; "
              "style-src 'unsafe-inline' https://cdnjs.cloudflare.com; "
              "font-src https://cdnjs.cloudflare.com; img-src data:; base-uri 'none'; form-action 'none'")
    head = (f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">'
            '<script>window.__WR_PREVIEW__ = true;</script>')
    # Render locally at once, even if the optional KaTeX CDN is slow or offline.
    return (html.replace('<head>', head, 1)
            .replace('<script src="https://cdnjs.', '<script async src="https://cdnjs.')
            .replace('<link rel="stylesheet" href="https://cdnjs.',
                     '<link rel="stylesheet" media="print" href="https://cdnjs.'))


class WebView(tk.Frame):
    """Attach a windowed CoreWebView2Controller directly to a Tk frame HWND."""
    def __init__(self, parent, received, failed):
        super().__init__(parent, bg=via.BG, width=1, height=1)
        self.received, self.failed = received, failed
        self.inbox = queue.SimpleQueue()
        self.environment = self.controller = self.web = self.task = None
        self.timer = self.deadline = None
        self.started = self.com_initialized = False
        self.bind('<Map>', self._mapped)
        self.bind('<Configure>', self._resize)
        self.bind('<Unmap>', self._hidden)
        self.bind('<Destroy>', self.close)

    def _mapped(self, event):
        if self.controller is not None:
            self.controller.IsVisible = True
            self._resize()
        elif not self.started:
            self.started = True
            self.timer = self.after_idle(self._start)

    def _start(self):
        self.timer = None
        try:
            # Initialize STA *before* loading the CLR. All WebView calls stay on
            # this thread. The CLI and hidden Tk tests never need the runtime.
            if ctypes.windll.ole32.CoInitializeEx(None, 2) < 0:
                raise RuntimeError('WebView2를 위한 Windows UI 스레드를 초기화하지 못했습니다.')
            self.com_initialized = True
            import WebView2  # Load the packaged Microsoft WebView2 assemblies.
            import clr
            clr.AddReference('System.Drawing')
            from Microsoft.Web.WebView2.Core import CoreWebView2Environment
            profile = Path(core.STATE_ROOT) / '.runtime' / 'WebView2'
            self.task = CoreWebView2Environment.CreateAsync(None, str(profile), None)
            self.deadline = time.monotonic() + 25
            self._pump()
        except ImportError:
            self._fail(RuntimeError('미리보기 구성 요소가 없습니다. Windows-Setup.ps1을 실행한 후 앱을 다시 여세요.'))
        except Exception as exc:
            self._fail(exc)

    def _pump(self):
        self.timer = None
        try:
            if self.deadline and time.monotonic() > self.deadline:
                raise TimeoutError('미리보기 시작 시간이 초과되었습니다.')
            if self.task is not None and self.task.IsCompleted:
                result = self.task.GetAwaiter().GetResult()
                if self.environment is None:
                    from System import IntPtr
                    self.environment = result
                    self.task = result.CreateCoreWebView2ControllerAsync(IntPtr(self.winfo_id()))
                else:
                    self.task = None
                    self._attach(result)
            self.drain_messages()
            self.timer = self.after(40, self._pump)
        except Exception as exc:
            self._fail(exc)

    def _attach(self, controller):
        self.controller = controller
        self._resize()
        controller.IsVisible = bool(self.winfo_ismapped())
        controller.AllowExternalDrop = False
        self.web = web = controller.CoreWebView2
        settings = web.Settings
        settings.AreDefaultContextMenusEnabled = False
        settings.AreDevToolsEnabled = False
        settings.AreBrowserAcceleratorKeysEnabled = False
        settings.IsStatusBarEnabled = False
        settings.IsZoomControlEnabled = False
        self.initial_navigation = True
        web.NavigationStarting += self._navigating
        web.NewWindowRequested += self._block_popup
        web.WebMessageReceived += self._message
        web.NavigateToString(preview_html())

    def _navigating(self, sender, args):
        # NavigateToString is the only navigation the preview needs.
        args.Cancel = not self.initial_navigation
        self.initial_navigation = False

    @staticmethod
    def _block_popup(sender, args):
        args.Handled = True

    def _message(self, sender, args):
        # Never re-enter Tcl/Tk from a .NET event inside the native message loop.
        if args.Source == 'about:blank':
            self.inbox.put(args.WebMessageAsJson)

    def drain_messages(self):
        # Also drain before saving, in case the user clicked the native toolbar
        # between the last WebView input event and the next Tk timer tick.
        while not self.inbox.empty():
            message = json.loads(self.inbox.get_nowait())
            if message.get('type') == 'ready':
                self.deadline = None
            self.received(message)

    def post(self, payload):
        if self.web is not None:
            self.web.PostWebMessageAsJson(payload)

    def _resize(self, event=None):
        if self.controller is not None:
            from System.Drawing import Rectangle
            self.controller.Bounds = Rectangle(0, 0, self.winfo_width(), self.winfo_height())

    def _hidden(self, event):
        if self.controller is not None:
            self.controller.IsVisible = False

    def _fail(self, exc):
        self.close()
        self.failed(str(exc).splitlines()[0] if str(exc) else type(exc).__name__)

    def close(self, event=None):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        if self.controller is not None:
            self.controller.Close()
        self.task = self.controller = self.web = self.environment = None
        if self.com_initialized:
            ctypes.windll.ole32.CoUninitialize()
            self.com_initialized = False
