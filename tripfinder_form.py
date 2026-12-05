"""Trip input dialog with columns sized to their actual widgets."""

import tkinter as tk
from tkinter import ttk


def trip_input_form(prompt, labels):
    root = tk.Tk()
    root.withdraw()
    root.title('Plan your trip')
    root.attributes('-topmost', True)
    root.columnconfigure(0, weight=1)
    form = ttk.Frame(root, padding='14p')
    form.grid(sticky='nsew')
    form.columnconfigure(1, weight=1)
    ttk.Label(form, text=prompt, justify='left', wraplength=root.winfo_pixels('320p')).grid(
        row=0, columnspan=2, sticky='w', pady=(0, '10p'))
    entries = {}
    for row, label in enumerate(labels, 1):
        ttk.Label(form, text=label).grid(row=row, column=0, padx=(0, '12p'), pady='4p', sticky='w')
        entry = ttk.Entry(form, width=30)
        entry.grid(row=row, column=1, pady='4p', sticky='ew')
        entries[label] = entry
    answers = {}

    def submit(_event=None):
        answers.update({label: entry.get() for label, entry in entries.items()})
        root.destroy()

    ttk.Button(form, text='Continue', command=submit).grid(
        row=len(labels) + 1, column=1, pady=('10p', 0), sticky='e')
    root.bind('<Return>', submit)
    root.bind('<Escape>', lambda _event: root.destroy())
    root.update_idletasks()
    root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())
    root.deiconify()
    next(iter(entries.values())).focus_set()
    root.mainloop()
    return answers
