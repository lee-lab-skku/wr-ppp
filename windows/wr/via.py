"""Tk adaptation of VIA UI 1.1, https://github.com/tom20250714/VIA-UI/tree/f08d789.

Colors and sizes follow tokens/tokens.json. Native ttk widgets retain the
platform keyboard bindings, IME and selection behavior.
"""
import ctypes
from math import ceil, hypot
import sys
from pathlib import Path
import tkinter as tk
from tkinter import font, ttk


LIGHT = ('#eef1f8', '#ffffff', '#f6f8fc', '#e1e6ef', '#b9c2d6',
         '#152036', '#64708a', '#4a55e8', '#eceefe', '#c9cdfb', '#b3263e')
DARK = ('#101522', '#1b2233', '#141b2a', '#303c54', '#4c5b76',
        '#edf1fc', '#aab6d0', '#a8afff', '#2b3457', '#424e84', '#ff99a9')
BG, SURFACE, FIELD, LINE, STRONG, INK, MUTED, ACCENT, SOFT, FOCUS, DANGER = LIGHT
BRAND = ('#2878e8', '#7024e8')
GAP = 16
ICONS = Path(__file__).with_name('icons')


def _mix(a, b, amount):
    if amount <= 0:
        return a
    if amount >= 1:
        return b
    channels = zip(bytes.fromhex(a[1:]), bytes.fromhex(b[1:]))
    return '#' + bytes(round(x + (y - x) * amount) for x, y in channels).hex()


def _tile(root, radius, fill, border=None, outside=None):
    """Draw a nine-slice background once. Tk repeats the center on resize."""
    # Tk copies each tile separately. A single-pixel center makes repainting
    # wide entries, cards and notes prohibitively slow on Windows.
    outside = outside or SURFACE
    half = 44 if isinstance(fill, tuple) else radius
    w, h = half + 32, radius + 12
    image = tk.PhotoImage(master=root, width=2 * w + 1, height=2 * h + 1)
    colors = [fill] * (2 * w + 1)
    if isinstance(fill, tuple):
        # The flat middle can repeat on buttons of different widths.
        colors = [_mix(*fill, 0.5 + (max(0, x - 32) + min(0, x + 32)) / (2 * half))
                  for x in range(-w, w + 1)]
    rows = []
    for y in range(radius + 1):
        row = []
        for x, color in enumerate(colors, start=-w):
            dx = max(0, abs(x) - (w - radius))
            coverage = radius + 1 - hypot(dx, y)
            if border:
                color = _mix(border, color, coverage - 1)
            row.append(_mix(outside, color, coverage))
        rows.append('{' + ' '.join(row) + '}')
    image.put(' '.join(rows[:0:-1] + [rows[0]] * (2 * (h - radius) + 1) + rows[1:]))
    return image, (half, radius)


def text_colors():
    return dict(background=SURFACE, foreground=INK, insertbackground=ACCENT,
                selectbackground=FOCUS, selectforeground=INK, inactiveselectbackground=SOFT,
                highlightbackground=LINE, highlightcolor=ACCENT)


class Theme:
    def __init__(self, root, dark=False):
        self.root = root
        self.images = []
        self.style = ttk.Style(root)
        family = 'Noto Sans KR' if 'Noto Sans KR' in font.families(root) else 'Malgun Gothic'
        self.body = (family, -14)
        self.editor = (family, -16)
        for widget in ('TEntry', 'TCombobox', 'Listbox'):
            root.option_add(f'*{widget}.font', self.body)
        self.icons = []
        self.set_dark(dark)
        self.logo = self._icon('report')
        root.bind_class('Tk', '<Map>', self._title_bar, add='+')
        root.bind_class('Toplevel', '<Map>', self._title_bar, add='+')

    def _icon(self, name):
        # Tk on Windows ignores PhotoImage gamma for 32-bit PNGs. Recolor
        # these tiny monochrome icons using their original alpha masks.
        normal = tk.PhotoImage(master=self.root, file=str(ICONS / f'{name}.png'))
        dark = normal.copy()
        muted = name.endswith('-muted')
        foreground, background = (DARK[6], DARK[1]) if muted else (DARK[7], DARK[8])
        black, white = [self.root.tk.call(str(normal), 'data', '-background', color)
                        for color in ('black', 'white')]
        for y, rows in enumerate(zip(black, white)):
            for x, (lo, hi) in enumerate(zip(*(row.split() for row in rows))):
                alpha = 1 - (int(hi[1:3], 16) - int(lo[1:3], 16)) / 255
                if alpha > 0:
                    dark.put(_mix(background, foreground, alpha), to=(x, y))
        icon = (dark if self.dark else normal).copy()
        self.icons.append((icon, normal, dark))
        return icon

    def _title_bar(self, event=None):
        if sys.platform != 'win32':
            return
        window = event.widget if event else self.root
        if not isinstance(window, (tk.Tk, tk.Toplevel)):
            return
        # Windows ignores DWMWA_USE_IMMERSIVE_DARK_MODE on older builds.
        value = ctypes.c_int(self.dark)
        hwnd = ctypes.c_void_p(int(window.wm_frame(), 0))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))

    def set_dark(self, dark):
        # One palette per Tcl application. Reuse the nine-slice images when
        # switching back without recreating editors, undo stacks or WebView2.
        global BG, SURFACE, FIELD, LINE, STRONG, INK, MUTED, ACCENT, SOFT, FOCUS, DANGER
        self.dark = dark
        BG, SURFACE, FIELD, LINE, STRONG, INK, MUTED, ACCENT, SOFT, FOCUS, DANGER = DARK if dark else LIGHT
        root = self.root
        root.configure(background=BG)
        root.option_add('*Toplevel.background', SURFACE)
        root.option_add('*Listbox.background', FIELD)
        root.option_add('*Listbox.foreground', INK)
        root.option_add('*Listbox.selectBackground', SOFT)
        root.option_add('*Listbox.selectForeground', INK)
        for icon, light_icon, dark_icon in self.icons:
            root.tk.call(str(icon), 'copy', str(dark_icon if dark else light_icon), '-compositingrule', 'set')
        name = 'via-dark' if dark else 'via-light'
        create = name not in self.style.theme_names()
        if create:
            self.style.theme_create(name, parent='clam')
        self.style.theme_use(name)
        if create:
            self._styles()
        if root.winfo_ismapped():
            self._title_bar()

    def _styles(self):
        s, family = self.style, self.body[0]
        s.configure('.', background=SURFACE, foreground=INK, font=self.body,
                    bordercolor=LINE, lightcolor=SURFACE, darkcolor=SURFACE,
                    selectbackground=FOCUS, selectforeground=INK, focuscolor=ACCENT)
        s.map('.', foreground=[('disabled', MUTED)], background=[('active', SURFACE)])
        s.configure('Page.TFrame', background=BG)
        s.configure('Rule.TFrame', background=LINE)
        s.configure('Accent.TLabel', foreground=ACCENT)
        s.configure('TLabel', padding=0)
        for name, size, color in [('Caption', 11, MUTED), ('Brand', 17, INK),
                                  ('Title', 21, INK), ('Heading', 15, INK),
                                  ('Field', 12, MUTED)]:
            s.configure(name + '.TLabel', foreground=color, font=(family, -size, 'bold'))
        s.configure('Hint.TLabel', foreground=MUTED, font=(family, -12))
        self.shape('Card.TFrame', 16, (SURFACE, LINE, BG))
        self.shape('Composer.TFrame', 12, (SURFACE, LINE))
        self.shape('Logo.TLabel', 12, (SOFT,), 'Label')
        s.configure('Logo.TLabel', anchor='center', padding=10)
        self.shape('Note.TLabel', 11, (SOFT,), 'Label')
        s.configure('Note.TLabel', foreground='#c5cdff' if self.dark else '#2d36a8',
                    font=(family, -13), padding=(12, 8))

        self.shape('TButton', 10, (SURFACE, LINE), 'Button',
                   pressed=(SOFT, FOCUS), focus=(SURFACE, ACCENT), active=(FIELD, STRONG))
        # All variants share the gradient's wide nine-slice border.
        self.shape('Primary.TButton', 10, (BRAND,), 'Button', disabled=((FIELD, FIELD), LINE),
                   pressed=(('#1b5eaa', '#4527a0'),), focus=(BRAND, INK),
                   active=(('#42a5f5', '#7c4dff'),))
        s.configure('TButton', font=(family, -13, 'bold'), width=0, padding=(12, 7), anchor='center')
        s.configure('Small.TButton', font=(family, -12, 'bold'), padding=(8, 5))
        s.configure('Tool.TButton', font=(family, -12, 'bold'), padding=(7, 4))
        self.shape('Mode.TRadiobutton', 10, (SURFACE,), 'Radiobutton',
                   selected_focus=(SOFT, ACCENT), selected=(SOFT,), focus=(FIELD, ACCENT), active=(FIELD,))
        s.configure('Mode.TRadiobutton', foreground=MUTED, font=(family, -13, 'bold'),
                    padding=(14, 7), anchor='center')
        s.map('Mode.TRadiobutton', foreground=[('selected', ACCENT)])
        self.shape('AI.TCheckbutton', 10, (SOFT,), 'Checkbutton',
                   selected=(BRAND,), focus=(SOFT, ACCENT), active=(FOCUS,))
        s.configure('AI.TCheckbutton', foreground=ACCENT, font=(family, -13, 'bold'),
                    padding=(13, 7), anchor='center')
        s.map('AI.TCheckbutton', foreground=[('selected', '#ffffff')])
        s.configure('Prompt.TButton', font=(family, -13), anchor='w', padding=(12, 9))
        s.configure('Assistant.TLabel', foreground=ACCENT if self.dark else '#3e49cf', font=(family, -16, 'bold'))
        s.configure('Activity.TLabel', foreground=ACCENT, font=(family, -13, 'bold'))
        s.configure('TCombobox', padding=(6, 4), arrowsize=12, arrowcolor=MUTED,
                    bordercolor=LINE, lightcolor=SURFACE, darkcolor=SURFACE)
        s.map('TCombobox', fieldbackground=[('!focus', FIELD), ('focus', FIELD)],
              background=[('active', SOFT), ('!active', FIELD)],
              foreground=[('disabled', MUTED), ('readonly', INK)], selectbackground=[('readonly', FIELD)],
              selectforeground=[('disabled', MUTED), ('readonly', INK)],
              bordercolor=[('focus', ACCENT), ('!focus', LINE)])
        s.configure('Primary.TButton', foreground='#ffffff', padding=(20, 8))
        s.configure('Danger.TButton', foreground=DANGER)
        s.configure('Warning.Small.TButton', foreground=DANGER)
        self.shape('TEntry', 9, (FIELD, LINE), 'Entry', focus=(SURFACE, ACCENT))
        s.configure('TEntry', padding=(10, 6), insertcolor=INK, fieldbackground=FIELD)
        s.map('TEntry', fieldbackground=[('focus', SURFACE), ('!focus', FIELD)])
        s.configure('TCheckbutton', font=(family, -13), indicatorbackground=FIELD)
        s.map('TCheckbutton', background=[('active', SURFACE)],
              indicatorbackground=[('selected', SOFT)], indicatorforeground=[('selected', ACCENT)])

        s.layout('TNotebook', [('Notebook.padding', {'sticky': 'nsew'})])
        s.configure('TNotebook', borderwidth=0, tabmargins=0)
        s.configure('Rail.TNotebook', tabposition='wn', tabmargins=(8, 14, 8, 0))
        for name, radius, size, padding in [('TNotebook.Tab', 9, 13, (10, 6)),
                                            ('Rail.TNotebook.Tab', 14, 11, (9, 10))]:
            self.shape(name, radius, (SURFACE,), 'Notebook',
                       selected_focus=(SOFT, ACCENT), selected=(SOFT,), active=(FIELD,))
            s.configure(name, padding=padding, font=(family, -size, 'bold'),
                        foreground=MUTED, anchor='center')
            s.map(name, foreground=[('selected', ACCENT)], expand=[('selected', 0)],
                  padding=[('selected', padding)])
        s.configure('Vertical.TScrollbar', troughcolor=FIELD, background=STRONG, arrowcolor=MUTED,
                    bordercolor=FIELD, lightcolor=STRONG, darkcolor=STRONG, arrowsize=11, gripcount=0)
        s.map('Vertical.TScrollbar', background=[('active', MUTED)])

    def shape(self, style, radius, normal, content=None, **states):
        """Customize the border while keeping ttk's native content element."""
        name = 'via.' + style + '.border'
        image, border = _tile(self.root, radius, *normal)
        self.images.append(image)  # Tk keeps just the name.
        variants = []
        for state, colors in states.items():
            variant, _ = _tile(self.root, radius, *colors)
            # A non-positive center tile can hang the Tk 8.6 redraw loop.
            if variant.width() <= 2 * border[0] or variant.height() <= 2 * border[1]:
                raise ValueError(f'Invalid tile dimensions for {style} ({state})')
            self.images.append(variant)
            variants.append((*state.split('_'), variant))
        self.style.element_create(name, 'image', image, *variants, border=border,
                                  padding=0, width=0, height=0, sticky='nsew')
        options = {'sticky': 'nsew'}
        if content:
            label = 'Entry.textarea' if content == 'Entry' else content + '.label'
            options['children'] = [(content + '.padding', {'sticky': 'nsew', 'children': [
                (label, {'sticky': 'nsew'})]})]
        self.style.layout(style, [(name, options)])

    def fit_rail(self, notebook):
        # Vertical tabs are right-aligned by Tk. Use the widest caption for
        # every tab so both the icon center and the clickable area line up.
        style = 'Rail.TNotebook.Tab'
        face = font.Font(self.root, font=self.style.lookup(style, 'font'))
        width = max(face.measure(notebook.tab(tab, 'text')) for tab in notebook.tabs())
        self.style.configure(style, width=ceil(width / face.measure('0')))

    def rail_icon(self, name):
        return self._icon(name + '-muted'), 'selected', self._icon(name + '-accent')


def card(parent, padding=(18, 14)):
    return ttk.Frame(parent, style='Card.TFrame', padding=padding)
