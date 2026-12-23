"""Tiny separate-process window used by spike_activate_window.py to steal foreground."""
from __future__ import annotations

import tkinter as tk


def main() -> None:
    root = tk.Tk()
    root.title("HTPC Activation Spike Distractor")
    root.geometry("360x140+80+80")
    tk.Label(
        root,
        text="Spike distractor window\n(another process holding foreground)",
        pady=30,
    ).pack(fill="both", expand=True)
    root.update()
    # Briefly lift/topmost so a freshly spawned helper can take foreground, then
    # release topmost so the target can legitimately cover it.
    try:
        root.attributes("-topmost", True)
        root.update()
        root.attributes("-topmost", False)
    except Exception:
        pass
    root.lift()
    root.focus_force()
    root.update()
    root.mainloop()


if __name__ == "__main__":
    main()
