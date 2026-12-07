"""Alice Desktop dark visual theme."""
BG = "#070b12"
PANEL = "#0d1420"
TEXT = "#e0eef5"
MUTED = "#8298ad"
ACCENT = "#2ce0e9"
VIOLET = "#aa72f8"


def apply_theme(root):
    from tkinter import ttk

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(
        ".",
        background=PANEL,
        foreground=TEXT,
        fieldbackground=PANEL,
        bordercolor="#223447",
        lightcolor=PANEL,
        darkcolor=PANEL,
        selectbackground="#293455",
        selectforeground=TEXT,
    )
    style.configure("TCombobox", padding=5, arrowsize=12)
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", PANEL), ("disabled", BG)],
        foreground=[("readonly", TEXT)],
    )
    style.configure(
        "Treeview",
        rowheight=26,
        background=PANEL,
        fieldbackground=PANEL,
        foreground=TEXT,
    )
    style.configure(
        "Treeview.Heading",
        background="#172437",
        foreground=ACCENT,
        relief="flat",
    )
    style.map("Treeview", background=[("selected", "#273858")])
    style.configure(
        "Vertical.TScrollbar",
        background="#1a2a40",
        troughcolor=BG,
        arrowcolor=MUTED,
        borderwidth=0,
    )
    style.map("Vertical.TScrollbar", background=[("active", "#334263")])
