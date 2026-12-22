"""Shared colors and ttk styles for the desktop panel."""
from tkinter import PhotoImage, ttk

BG, SURFACE, FIELD = '#10141c', '#1b222e', '#111721'
FG, DIM, EDGE, ACCENT = '#eef2f8', '#a9b7ca', '#384557', '#ff9c76'
FONT = ('Microsoft YaHei UI', 9)


def _button_shapes(root, style):
    # Stretch the center of a small transparent tile, keeping the corners intact.
    root.button_tiles = {}
    def tile(color):
        if color not in root.button_tiles:
            image = PhotoImage(master=root, width=16, height=16)
            for y, inset in enumerate((4, 2, 1, 1, 0, 0, 0, 0)):
                for row in (y, 15 - y):
                    image.put(color, to=(inset, row, 16 - inset, row + 1))
            root.button_tiles[color] = image
        return root.button_tiles[color]

    for name, normal, hover, pressed in (
        ('TButton', '#293546', '#38475c', '#202938'),
        ('Primary.TButton', ACCENT, '#ffb594', '#f48766'),
    ):
        shape = name + '.shape'
        style.element_create(shape, 'image', tile(normal), ('disabled', tile('#252e3d')),
                             ('pressed', tile(pressed)), ('active', tile(hover)), border=6, sticky='nsew')
        style.layout(name, [(shape, {'sticky': 'nsew', 'children': [
            ('Button.focus', {'sticky': 'nsew', 'children': [
                ('Button.padding', {'sticky': 'nsew', 'children': [
                    ('Button.label', {'sticky': 'nsew'})]})]})]})])


def configure_appearance(root):
    style = ttk.Style(root)
    style.theme_use('clam')
    _button_shapes(root, style)
    style.configure('TFrame', background=SURFACE)
    style.configure('TLabel', background=SURFACE, foreground=FG, font=FONT)
    style.configure('Muted.TLabel', foreground=DIM)
    style.configure('TSeparator', background=EDGE, bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE)
    style.configure('TNotebook', background=BG, borderwidth=0,
                    bordercolor=SURFACE, lightcolor=SURFACE, darkcolor=SURFACE)
    style.configure('TNotebook.Tab', font=('Microsoft YaHei UI', 10, 'bold'), padding=(16, 8), background=BG,
                    foreground=DIM, borderwidth=0, bordercolor=BG, lightcolor=BG, darkcolor=BG)
    style.map('TNotebook.Tab', background=[('selected', '#473033'), ('active', SURFACE)],
              foreground=[('selected', '#ffb899'), ('active', FG)],
              padding=[('selected', [16, 8]), ('!selected', [16, 8])],
              lightcolor=[('selected', '#473033'), ('!selected', BG)],
              expand=[('selected', [0, 0, 0, 0])])

    style.configure('TButton', font=FONT, width=0, padding=(7, 2), background=SURFACE, foreground=FG, anchor='center')
    style.map('TButton', background=[('disabled', SURFACE), ('active', SURFACE)], foreground=[('disabled', '#8998ac')])
    style.configure('Header.TButton', background=BG)
    style.map('Header.TButton', background=[('disabled', BG), ('active', BG)])
    style.configure('Primary.TButton', foreground='#2a1620', font=('Microsoft YaHei UI', 9, 'bold'))
    style.configure('Section.TLabel', font=('Microsoft YaHei UI', 10, 'bold'))
    style.configure('Banner.TLabel', background='#242e3e', foreground='#cbd7e7', padding=(12, 9))
    style.map('Primary.TButton', foreground=[('disabled', DIM), ('!disabled', '#2a1620')])
    style.configure('TCheckbutton', background=SURFACE, foreground=FG, font=FONT, padding=(0, 3), indicatorbackground=FIELD, indicatorforeground=FG)
    style.map('TCheckbutton', indicatorbackground=[('selected', ACCENT)], background=[('active', SURFACE)], foreground=[('disabled', '#888fa9')])
    style.configure('Horizontal.TScale', background=ACCENT, troughcolor=FIELD,
                    bordercolor=FIELD, lightcolor=ACCENT, darkcolor=ACCENT, gripcount=0,
                    sliderlength=16, sliderthickness=16)
    style.configure('Horizontal.TProgressbar', background='#60d9b8', troughcolor=FIELD,
                    bordercolor=FIELD, lightcolor='#60d9b8', darkcolor='#60d9b8')
    for name in ('TEntry', 'TCombobox'):
        style.configure(name, fieldbackground=FIELD, foreground=FG, background='#26303f',
                        bordercolor=EDGE, lightcolor=FIELD, darkcolor=FIELD,
                        arrowcolor=DIM, insertcolor=FG, padding=(8, 5))
        style.map(name, fieldbackground=[('readonly', FIELD)], foreground=[('readonly', FG)],
                  selectbackground=[('readonly', FIELD)], selectforeground=[('readonly', FG)],
                  background=[('readonly', '#26303f'), ('active', '#343f51')],
                  bordercolor=[('focus', '#ffab86')])
    for option, value in {'background': FIELD, 'foreground': FG, 'selectBackground': ACCENT,
                          'selectForeground': '#2a1620', 'font': FONT}.items():
        root.option_add('*TCombobox*Listbox.' + option, value)
