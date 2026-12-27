"""Local owner controls. The phone cannot create goals or resume work."""

import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from . import missions as m


def build(root):
    root.title("Lena AI   •   Owner Control")
    root.geometry("940x710")
    view = ttk.Frame(root, padding=18)
    view.pack(fill="both", expand=True)
    status = ttk.Label(view, font=("Segoe UI", 14, "bold"))
    status.pack(anchor="w")
    bar = ttk.Frame(view)
    bar.pack(fill="x", pady=10)
    automatic = tk.BooleanVar(value=(m.folder() / "ambient").is_file())
    table = ttk.Treeview(
        view, columns=("goal", "status", "runs", "next"), show="headings", height=6
    )
    for col, title, width in zip(
        table["columns"],
        ["Goal", "Status", "Reports", "Next local run"],
        [405, 105, 75, 145],
    ):
        table.heading(col, text=title)
        table.column(col, width=width)
    table.pack(fill="x")
    actions = ttk.Frame(view)
    actions.pack(fill="x", pady=8)
    detail = ScrolledText(view, wrap="word", font=("Segoe UI", 11), padx=12, pady=8)
    detail.pack(fill="both", expand=True)

    def selected():
        if not table.selection():
            raise ValueError("Select a goal first.")
        return table.selection()[0]

    def show(*_):
        if not table.selection():
            return
        r = m.load()[selected()]
        lines = [
            r["goal"],
            f"Every {r['interval']} hours • {r['runs']} reports maximum",
            "Public search query — " + (r["query"] or "off"),
            m.reliability(r),
            "Owner feedback — " + r["feedback"],
            r["error"],
        ]
        for entry in reversed(r["history"]):
            lines += [
                time.ctime(entry["time"]),
                entry["plan"],
                entry["work"],
                "Next step — " + entry["next_step"],
                "Lesson — " + entry["lesson"],
                *entry["sources"],
            ]
        detail.configure(state="normal")
        detail.delete("1.0", "end")
        detail.insert("end", "\n\n".join(lines))
        detail.configure(state="disabled")

    table.bind("<<TreeviewSelect>>", show)

    def refresh():
        status.configure(
            text="Background work paused"
            if m.paused()
            else "Lena AI   /   Background work enabled"
        )
        for key, r in m.load().items():
            values = (
                r["goal"][:75],
                r["state"],
                f"{r['completed']}/{r['runs']}",
                (
                    time.strftime("%b %d  %H:%M", time.localtime(r["due"]))
                    if r["due"]
                    else "When idle"
                )
                if r["state"] == "active"
                else "—",
            )
            if table.exists(key):
                table.item(key, values=values)
            else:
                table.insert("", "end", iid=key, values=values)
        show()

    def run(fn):
        try:
            fn()
            refresh()
        except Exception as e:
            messagebox.showerror(
                "Owner Control",
                str(e)
                if isinstance(e, ValueError)
                else "Unable to update. Refresh and try again.",
            )

    def button(frame, text, fn):
        ttk.Button(frame, text=text, command=lambda: run(fn)).pack(side="left", padx=3)

    def new():
        win = tk.Toplevel(root)
        win.title("New local goal")
        win.transient(root)
        fields = []
        for label, value in [
            ("Goal and success criteria", ""),
            ("Hours between reports", "24"),
            ("Maximum reports", "7"),
            (
                "Optional fixed public search query • sent to search providers each run",
                "",
            ),
        ]:
            ttk.Label(win, text=label).pack(anchor="w", padx=14, pady=4)
            box = ttk.Entry(win, width=85)
            box.insert(0, value)
            box.pack(padx=14)
            fields.append(box)
        tasks = tk.BooleanVar()
        ttk.Checkbutton(win, text="Use open task titles locally", variable=tasks).pack(
            anchor="w", padx=12
        )

        def start():
            goal, hours, limit, query = [e.get() for e in fields]
            key = m.create(
                goal, int(hours), int(limit), query, tasks.get()
            )
            win.destroy()
            refresh()
            table.selection_set(key)

        ttk.Button(
            win, text="Authorize recurring local reports", command=lambda: run(start)
        ).pack(pady=12)

    def feedback():
        key = selected()
        value = simpledialog.askstring(
            "Guide the next run",
            "What worked or needs changing?",
            initialvalue=m.load()[key]["feedback"],
        )
        if value is not None:
            m.update(key, "feedback", value)

    button(bar, "Pause goals and schedules", lambda: m.flag("paused", True))
    button(
        bar,
        "Resume background work",
        lambda: (
            messagebox.askyesno(
                "Resume", "Resume due schedules and goals?"
            )
            and m.flag("paused", False)
        ),
    )
    ttk.Checkbutton(
        bar,
        text="Local activity context and resource alerts",
        variable=automatic,
        command=lambda: run(lambda: m.flag("ambient", automatic.get())),
    ).pack(side="left", padx=6)
    button(actions, "New goal", new)
    button(actions, "Pause goal", lambda: m.update(selected(), "pause"))
    button(actions, "Resume goal", lambda: m.update(selected(), "resume"))
    button(actions, "Give feedback", feedback)
    button(actions, "Refresh", refresh)
    ttk.Label(
        view,
        text="Keep Lena running. Reports stay local. Pausing cannot recall requests already sent.",
    ).pack(anchor="w", pady=5)
    refresh()

    def poll():
        if (m.folder() / "goals.json").exists():
            try:
                stamp = (m.folder() / "goals.json").stat().st_mtime_ns
                if getattr(poll, "stamp", 0) != stamp:
                    refresh()
                    poll.stamp = stamp
            except (OSError, ValueError):
                pass
        status.configure(
            text="Background work paused"
            if m.paused()
            else "Lena AI   /   Background work enabled"
        )
        root.after(4000, poll)

    root.after(4000, poll)


if __name__ == "__main__":
    root = tk.Tk()
    build(root)
    root.mainloop()
