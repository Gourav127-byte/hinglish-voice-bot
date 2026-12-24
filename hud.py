"""Minimal, always-on-top floating JARVIS HUD (zero extra dependencies, tkinter).

Thread-safety guarantees (Phase B.2):
  - All Tk widget creation, updates, callbacks, and destruction happen strictly
    on the dedicated HUD owner thread via `root.after(...)`.
  - Background threads communicate solely through a thread-safe event queue.
  - `close()` is idempotent and joins the non-daemon Tk thread when called from
    another thread, preventing `Tcl_AsyncDelete` during interpreter shutdown.
  - `gc.collect()` runs inside the Tk thread before exit after clearing local
    widget references so Tcl async handlers are never finalized on the wrong thread.
"""

import gc
import math
import queue
import threading
import tkinter as tk


STATE_COLORS = {
    "standby": ("#818cf8", "#312e81", "STANDBY"),
    "connecting": ("#f59e0b", "#78350f", "CONNECTING..."),
    "listening": ("#38bdf8", "#0c4a6e", "LISTENING"),
    "speaking": ("#e0f2fe", "#0284c7", "SPEAKING"),
    "thinking": ("#a78bfa", "#4c1d95", "THINKING"),
    "executing_action": ("#fb7185", "#881337", "EXECUTING"),
    "action": ("#fb7185", "#881337", "EXECUTING"),
    "muted": ("#64748b", "#1e293b", "MUTED"),
    "reconnecting": ("#fb923c", "#7c2d12", "RECONNECTING"),
    "error": ("#ef4444", "#7f1d1d", "ERROR"),
    "shutting_down": ("#475569", "#0f172a", "CLOSING..."),
}


class JarvisHUD:
    """Thread-safe floating HUD window that runs tkinter strictly on one owner thread."""

    def __init__(self, on_toggle_mute=None, on_wake=None, on_quit=None):
        self._on_toggle_mute = on_toggle_mute
        self._on_wake = on_wake
        self._on_quit = on_quit
        self._events: queue.Queue = queue.Queue()
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._closed = False
        self._started = False
        self._thread: threading.Thread | None = None

        # Animated visual state (mutated only inside Tk thread's tick())
        self._state = "connecting"
        self._transcript = "Initializing Gemini 3.8 Live..."
        self._level = 0.0
        self._muted = False
        self._phase = 0.0
        self._drag_offset = (0, 0)

    def start(self):
        with self._lock:
            if self._started or self._closed:
                return
            self._started = True
            # Non-daemon thread so close() joins cleanly before interpreter teardown
            self._thread = threading.Thread(target=self._run, name="jarvis-hud-tk", daemon=False)
            t = self._thread
        t.start()
        self._ready.wait(timeout=4.0)

    def set_state(self, state: str):
        if not self._closed:
            self._events.put(("state", state))

    def set_transcript(self, text: str):
        if not self._closed:
            short = (text or "").strip().replace("\n", " ")
            if len(short) > 68:
                short = "…" + short[-67:]
            self._events.put(("transcript", short))

    def set_level(self, level: float):
        if not self._closed:
            clamped = max(0.0, min(1.0, float(level)))
            self._events.put(("level", clamped))

    def set_muted(self, muted: bool):
        if not self._closed:
            self._events.put(("muted", bool(muted)))

    def is_alive(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    def close(self, timeout: float = 3.0):
        """Idempotent thread-safe HUD shutdown."""
        with self._lock:
            already_closed = self._closed
            self._closed = True
            t = self._thread
        if not already_closed:
            self._events.put(("close", None))
        if t is not None and t.is_alive() and threading.current_thread() is not t:
            t.join(timeout=timeout)

    def _run(self):
        root = None
        after_id = None
        widgets = []
        try:
            root = tk.Tk()
            root.title("JARVIS HUD")
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.attributes("-alpha", 0.94)
            root.protocol("WM_DELETE_WINDOW", self._handle_quit)

            bg = "#07090f"
            border = "#1e293b"
            root.configure(bg=bg)

            w, h = 280, 118
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            root.geometry(f"{w}x{h}+{sw - w - 24}+{sh - h - 72}")

            frame = tk.Frame(root, bg=bg, highlightbackground=border, highlightthickness=1)
            frame.pack(fill="both", expand=True)

            canvas = tk.Canvas(frame, width=88, height=88, bg=bg, highlightthickness=0)
            canvas.place(x=10, y=14)

            status_lbl = tk.Label(
                frame, text="CONNECTING...", bg=bg, fg="#f59e0b",
                font=("Segoe UI", 8, "bold"), anchor="w"
            )
            status_lbl.place(x=108, y=16, width=158)

            title_lbl = tk.Label(
                frame, text="JARVIS", bg=bg, fg="#f1f5f9",
                font=("Segoe UI", 13, "bold"), anchor="w"
            )
            title_lbl.place(x=108, y=32, width=120)

            trans_lbl = tk.Label(
                frame, text=self._transcript, bg=bg, fg="#94a3b8",
                font=("Segoe UI", 8), anchor="w", justify="left", wraplength=160
            )
            trans_lbl.place(x=108, y=58, width=162, height=34)

            mute_btn = tk.Button(
                frame, text="Mute", bg="#111827", fg="#cbd5e1",
                activebackground="#1f2937", activeforeground="#f8fafc",
                bd=0, font=("Segoe UI", 7, "bold"), cursor="hand2",
                command=self._handle_mute,
            )
            mute_btn.place(x=200, y=14, width=40, height=20)

            close_btn = tk.Button(
                frame, text="×", bg=bg, fg="#64748b",
                activebackground="#7f1d1d", activeforeground="#fff",
                bd=0, font=("Segoe UI", 10, "bold"), cursor="hand2",
                command=self._handle_quit,
            )
            close_btn.place(x=246, y=12, width=22, height=22)

            widgets = [frame, canvas, status_lbl, title_lbl, trans_lbl, mute_btn, close_btn]

            def on_drag_start(e):
                self._drag_offset = (e.x_root - root.winfo_x(), e.y_root - root.winfo_y())

            def on_drag_move(e):
                nx = e.x_root - self._drag_offset[0]
                ny = e.y_root - self._drag_offset[1]
                root.geometry(f"+{nx}+{ny}")

            for widget in (frame, canvas, title_lbl, status_lbl, trans_lbl):
                widget.bind("<ButtonPress-1>", on_drag_start)
                widget.bind("<B1-Motion>", on_drag_move)

            self._ready.set()

            def draw_orb():
                canvas.delete("all")
                cx, cy = 44, 44
                primary, glow, label_txt = STATE_COLORS.get(self._state, STATE_COLORS["listening"])
                pulse = (math.sin(self._phase) + 1.0) * 0.5
                boost = self._level * 8.0

                r_outer = 32 + pulse * 3.5 + boost * 0.6
                canvas.create_oval(cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer, outline=glow, width=2)

                start_a = (self._phase * 52) % 360
                r_arc = 26 + pulse * 1.5
                for offset in (0, 120, 240):
                    canvas.create_arc(
                        cx - r_arc, cy - r_arc, cx + r_arc, cy + r_arc,
                        start=start_a + offset, extent=68, style="arc",
                        outline=primary, width=2.2
                    )

                r_mid = 16 + self._level * 4.5 + pulse * 1.2
                canvas.create_oval(cx - r_mid, cy - r_mid, cx + r_mid, cy + r_mid, outline=primary, width=1.6)

                r_core = 8 + self._level * 3.0 + pulse * 1.4
                canvas.create_oval(cx - r_core, cy - r_core, cx + r_core, cy + r_core, fill=primary, outline="")

                status_lbl.config(text=label_txt, fg=primary)
                trans_lbl.config(text=self._transcript)
                mute_btn.config(
                    text="Wake" if self._state == "standby" else ("Unmute" if self._muted else "Mute"),
                    bg="#312e81" if self._state == "standby" else ("#334155" if self._muted else "#111827"),
                    fg="#e0e7ff" if self._state == "standby" else ("#f8fafc" if self._muted else "#cbd5e1"),
                )

            def tick():
                nonlocal after_id
                while True:
                    try:
                        kind, val = self._events.get_nowait()
                    except queue.Empty:
                        break
                    if kind == "state":
                        self._state = val
                    elif kind == "transcript":
                        self._transcript = val
                    elif kind == "level":
                        self._level = max(val, self._level * 0.72)
                    elif kind == "muted":
                        self._muted = val
                    elif kind == "close":
                        if after_id is not None:
                            try:
                                root.after_cancel(after_id)
                            except Exception:
                                pass
                            after_id = None
                        try:
                            root.destroy()
                        except Exception:
                            pass
                        return

                if self._state == "speaking":
                    self._phase += 0.22
                elif self._state in ("action", "executing_action"):
                    self._phase += 0.30
                elif self._state in ("reconnecting", "thinking"):
                    self._phase += 0.16
                elif self._state == "muted":
                    self._phase += 0.03
                else:
                    self._phase += 0.09

                self._level *= 0.86
                draw_orb()
                after_id = root.after(40, tick)

            after_id = root.after(0, tick)
            root.mainloop()
        finally:
            self._ready.set()
            widgets.clear()
            if after_id is not None and root is not None:
                try:
                    root.after_cancel(after_id)
                except Exception:
                    pass
                after_id = None
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass
                if getattr(tk, "_default_root", None) is root:
                    tk._default_root = None
            # Break local closure references so Tcl objects finalize on this owner thread
            try:
                del tick, draw_orb, on_drag_start, on_drag_move
            except UnboundLocalError:
                pass
            try:
                del frame, canvas, status_lbl, title_lbl, trans_lbl, mute_btn, close_btn
            except UnboundLocalError:
                pass
            root = None
            gc.collect()

    def _handle_mute(self):
        if self._state == "standby" and callable(self._on_wake):
            self._on_wake()
        elif callable(self._on_toggle_mute):
            self._on_toggle_mute()

    def _handle_quit(self):
        # Queue close on the Tk thread and trigger central shutdown callback safely
        with self._lock:
            already_closed = self._closed
            self._closed = True
        if not already_closed:
            self._events.put(("close", None))
        if callable(self._on_quit):
            self._on_quit()
