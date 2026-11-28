"""Present the adaptive TPU's four-job hardware demo on a desktop dashboard."""

import argparse
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import ttk

from tpu_client import TpuClient
from tpu_demo import demo_jobs, verify_job

BG = "#10141e"
PANEL = "#192233"
TEXT = "#f0f4ff"
MUTED = "#a9b8cd"
ACCENT = "#70e8ce"
FAIL = "#ff8797"


def run_board_demo(open_client, jobs, emit):
    """Run serial I/O on a worker and report observed events to the UI."""
    job_index = None
    try:
        with open_client() as client:
            info = client.info()
            emit("board", info)
            if info.isolated or info.active_bits != 8 or info.installed_partials != (8, 16, 32):
                raise RuntimeError("Start with the full INT8 image and an ELF containing all three partials.")
            before = info.active_bits
            for job_index, job in enumerate(jobs):
                emit("start", job_index)
                result = client.matmul(job.a, job.b)
                after = client.info()
                if after.isolated or after.active_bits != result.precision:
                    raise RuntimeError("Read-back of the resident RM disagrees with the job result.")
                if before != after.active_bits and result.switch_us <= 0:
                    raise RuntimeError("A changed resident RM was reported without measured switch time.")
                verify_job(job, result)
                emit("pass", job_index, result, after)
                before = after.active_bits
            emit("complete")
    except Exception as error:
        emit("error", job_index, str(error))


class Dashboard:
    def __init__(self, root, port):
        self.root = root
        self.jobs = tuple(demo_jobs())
        self.events = Queue()
        self.port = tk.StringVar(value=port)
        self.root.title("Adaptive TPU | ZedBoard")
        self.root.geometry("1070x650")
        self.root.minsize(940, 575)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.root.destroy)

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=TEXT, borderwidth=0, rowheight=42,
                        font=("Segoe UI", 11))
        style.configure("Treeview.Heading", background="#263349", foreground=TEXT,
                        font=("Segoe UI", 10, "bold"), padding=8)
        style.map("Treeview", background=[("selected", "#283852")],
                  foreground=[("selected", TEXT)])

        body = tk.Frame(root, bg=BG, padx=28, pady=24)
        body.pack(fill="both", expand=True)
        self.label(body, "ZEDBOARD  /  LIVE HARDWARE", 11, ACCENT).pack(anchor="w")
        self.label(body, "Adaptive TPU", 33, bold=True).pack(anchor="w", pady=(0, 4))
        self.label(body, "One tensor shape. Four jobs. The FPGA switches precision as the data changes.",
                   12, MUTED).pack(anchor="w")

        controls = tk.Frame(body, bg=BG)
        controls.pack(fill="x", pady=(16, 12))
        self.label(controls, "USB-UART port", 11, MUTED).pack(side="left")
        self.port_entry = ttk.Entry(controls, textvariable=self.port, width=12)
        self.port_entry.pack(side="left", padx=9)
        self.run_button = tk.Button(controls, text="Run live demo", command=self.start,
                                    bg=ACCENT, fg=BG, activebackground="#acffec",
                                    disabledforeground="#556e79", relief="flat",
                                    padx=16, pady=6, font=("Segoe UI", 11, "bold"))
        self.run_button.pack(side="left")
        self.board = self.label(controls, "Board not checked", 11, MUTED)
        self.board.pack(side="right")

        columns = (
            ("range", "Operand range", 126), ("rm", "Selected array", 136),
            ("pcap", "PCAP switch", 110), ("accel", "FPGA + AXI", 110),
            ("uart", "Host round trip", 135), ("result", "Verified outputs", 166),
        )
        self.table = ttk.Treeview(body, columns=[key for key, _, _ in columns],
                                  show="tree headings", height=len(self.jobs))
        self.table.heading("#0", text="Job")
        self.table.column("#0", width=55, minwidth=45, stretch=False, anchor="center")
        for key, title, width in columns:
            self.table.heading(key, text=title)
            self.table.column(key, width=width, minwidth=85, anchor="center")
        self.table.pack(fill="x")
        for tag, color in (("pass", ACCENT), ("failed", FAIL), ("pending", MUTED)):
            self.table.tag_configure(tag, foreground=color)

        self.label(body, "A: 2 × 9 × 11     B: 11 × 7 (broadcast)     C: 2 × 9 × 7 per job",
                   11, MUTED).pack(anchor="w", pady=(8, 12))
        self.detail = self.label(body, "", 12, TEXT)
        self.detail.pack(anchor="w")
        self.status = self.label(body, "", 11, MUTED)
        self.status.configure(wraplength=835, justify="left")
        self.status.pack(anchor="w", pady=(7, 0))
        self.clear()
        self.root.after(30, self.poll)

    @staticmethod
    def label(parent, text, size, color=TEXT, bold=False):
        return tk.Label(parent, text=text, fg=color, bg=BG,
                        font=("Segoe UI", size, "bold" if bold else "normal"))

    def clear(self):
        for item in self.table.get_children():
            self.table.delete(item)
        for i, job in enumerate(self.jobs):
            lo, hi = job.operand_range
            self.table.insert("", "end", iid=str(i), text=str(i + 1),
                              values=(f"{lo:,} … {hi:,}", "—", "—", "—", "—", "Ready"),
                              tags=("pending",))
        self.detail.configure(text="Verification: every FPGA output is compared with exact Python integers.")
        self.status.configure(text="Connect the ZedBoard USB-UART and close PuTTY before starting.", fg=MUTED)

    def start(self):
        port = self.port.get().strip()
        if not port:
            self.status.configure(text="Enter the ZedBoard COM port.", fg=FAIL)
            return
        self.clear()
        self.board.configure(text=f"Opening {port}…", fg=MUTED)
        self.run_button.configure(state="disabled")
        self.port_entry.configure(state="disabled")
        Thread(target=run_board_demo,
               args=(lambda: TpuClient.open(port), self.jobs,
                     lambda *event: self.events.put(event)), daemon=True).start()

    def set_board(self, info):
        resident = f"INT{info.active_bits}" if info.active_bits else "unknown"
        images = "/".join(map(str, info.installed_partials)) or "none"
        state = " · isolated" if info.isolated else ""
        self.board.configure(text=f"Resident {resident}  |  DDR images {images}{state}",
                             fg=FAIL if info.isolated else ACCENT)

    def poll(self):
        try:
            while True:
                kind, *args = self.events.get_nowait()
                if kind == "board":
                    self.set_board(args[0])
                elif kind == "start":
                    i = args[0]
                    self.table.set(str(i), "result", "Running…")
                    self.status.configure(text=f"Waiting for hardware result for job {i + 1}…")
                elif kind == "pass":
                    i, result, info = args
                    row, job = str(i), self.jobs[i]
                    self.set_board(info)
                    self.table.set(row, "rm", f"INT{result.precision} · {result.tile_side}×{result.tile_side}")
                    self.table.set(row, "pcap", f"{result.switch_us / 1000:.2f} ms" if result.switch_us else "Resident")
                    self.table.set(row, "accel", f"{result.accelerator_us / 1000:.2f} ms")
                    self.table.set(row, "uart", f"{result.elapsed_seconds * 1000:.1f} ms")
                    self.table.set(row, "result", f"{len(job.expected)}/{len(job.expected)} PASS")
                    self.table.item(row, tags=("pass",))
                    self.detail.configure(text=f"Job {i + 1} · C[0, 0, 0]:  FPGA {result.data[0]:,}   =   Python {job.expected[0]:,}")
                elif kind == "error":
                    i, message = args
                    if i is not None:
                        self.table.set(str(i), "result", "FAIL")
                        self.table.item(str(i), tags=("failed",))
                        self.board.configure(text="Board state needs recheck", fg=MUTED)
                    self.finish(message, FAIL)
                elif kind == "complete":
                    count = sum(len(job.expected) for job in self.jobs)
                    self.finish(f"{count} values verified across four jobs. INT8 → INT16 → INT32 → INT8.", ACCENT)
        except Empty:
            pass
        self.root.after(30, self.poll)

    def finish(self, message, color):
        self.status.configure(text=message, fg=color)
        self.run_button.configure(state="normal")
        self.port_entry.configure(state="normal")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", nargs="?", default="", help="USB-UART port such as COM3")
    args = parser.parse_args()
    root = tk.Tk()
    Dashboard(root, args.port)
    root.mainloop()


if __name__ == "__main__":
    main()
