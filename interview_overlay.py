"""
Interview Answer Overlay — Live AI Edition
==========================================
Screen-capture-invisible floating overlay for Windows.
Uses SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) so the window
is completely invisible to Zoom / Google Meet screen sharing.

Captures system audio (speaker loopback) → Speech-to-Text → Gemini AI → Answer on overlay.

Requirements:
  python -m pip install SpeechRecognition pyaudiowpatch google-generativeai

Run:
  python interview_overlay.py
"""

import tkinter as tk
from tkinter import font as tkfont, simpledialog, messagebox
import ctypes
import ctypes.wintypes
import threading
import queue
import time
import os
import sys
import speech_recognition as sr
import pyaudiowpatch as pyaudio
import google.generativeai as genai

# ──────────────────────────────────────────────────────────────────────────────
# ██  CONFIGURATION — Edit these before running  █████████████████████████████
# ──────────────────────────────────────────────────────────────────────────────
GEMINI_API_KEY = "YOUR_GEMINI_API_KEY_HERE"   # <-- Paste your Gemini API key

GEMINI_MODEL   = "gemini-1.5-flash"           # Fast & free-tier friendly

SYSTEM_PROMPT  = (
    "You are a concise and expert interview assistant. "
    "When given a question or topic from an interview, provide a clear, "
    "structured answer as if you are the interviewee. "
    "Be concise (under 200 words), use bullet points where helpful, "
    "and always give a confident, direct answer. "
    "If the input is not a question or is unclear, respond with: "
    "'[Listening... waiting for a clear question]'"
)

# How long a pause (seconds) triggers sending text to AI
SPEECH_PAUSE_THRESHOLD = 2.5

# ──────────────────────────────────────────────────────────────────────────────

WDA_EXCLUDEFROMCAPTURE = 0x00000011


# ── Color palette ─────────────────────────────────────────────────────────────
C = {
    "bg":        "#0d1117",
    "sidebar":   "#161b22",
    "card":      "#1c2128",
    "border":    "#30363d",
    "accent":    "#58a6ff",
    "accent2":   "#3fb950",
    "text":      "#e6edf3",
    "muted":     "#8b949e",
    "highlight": "#1f3a5c",
    "answer_bg": "#0d1117",
    "tag":       "#21262d",
    "warn":      "#f85149",
    "live":      "#f0883e",   # orange for live transcription
    "ai":        "#bc8cff",   # purple for AI response
}


# ── Win32 helper ──────────────────────────────────────────────────────────────
def exclude_from_capture(hwnd: int) -> bool:
    try:
        result = ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
        return result != 0
    except Exception as e:
        print(f"[WARN] SetWindowDisplayAffinity failed: {e}")
        return False


# ── Loopback audio capture thread ─────────────────────────────────────────────
class AudioCaptureThread(threading.Thread):
    """
    Captures WASAPI loopback (speaker output) and feeds audio frames
    into a SpeechRecognition AudioData queue for transcription.
    """

    def __init__(self, text_queue: queue.Queue, status_callback):
        super().__init__(daemon=True)
        self.text_queue = text_queue
        self.status_callback = status_callback
        self._stop_event = threading.Event()
        self.recognizer = sr.Recognizer()
        self.recognizer.energy_threshold = 300
        self.recognizer.dynamic_energy_threshold = True
        self.recognizer.pause_threshold = SPEECH_PAUSE_THRESHOLD

    def stop(self):
        self._stop_event.set()

    def run(self):
        try:
            pa = pyaudio.PyAudio()

            # Find the default WASAPI loopback device
            loopback_device = None
            try:
                wasapi_info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
                default_speakers_idx = wasapi_info["defaultOutputDevice"]
                default_speakers = pa.get_device_info_by_index(default_speakers_idx)

                # Look for the loopback version of the default output
                for i in range(pa.get_device_count()):
                    dev = pa.get_device_info_by_index(i)
                    if (
                        dev.get("isLoopbackDevice", False)
                        and dev["name"] == default_speakers["name"]
                    ):
                        loopback_device = dev
                        loopback_device["index"] = i
                        break
            except Exception as e:
                self.status_callback(f"⚠ WASAPI error: {e}", C["warn"])
                pa.terminate()
                return

            if loopback_device is None:
                self.status_callback("⚠ No loopback device found", C["warn"])
                pa.terminate()
                return

            sample_rate = int(loopback_device["defaultSampleRate"])
            channels = loopback_device["maxInputChannels"]
            device_idx = loopback_device["index"]

            self.status_callback(
                f"🎙 Listening on: {loopback_device['name'][:40]}", C["accent2"]
            )

            CHUNK = 1024
            FORMAT = pyaudio.paInt16

            stream = pa.open(
                format=FORMAT,
                channels=channels,
                rate=sample_rate,
                input=True,
                input_device_index=device_idx,
                frames_per_buffer=CHUNK,
                stream_callback=None,
            )

            frames = []
            silence_start = None
            talking = False
            recognizer = sr.Recognizer()
            recognizer.pause_threshold = SPEECH_PAUSE_THRESHOLD

            while not self._stop_event.is_set():
                data = stream.read(CHUNK, exception_on_overflow=False)
                frames.append(data)

                # Analyze energy
                import audioop
                rms = audioop.rms(data, 2)

                if rms > 200:
                    talking = True
                    silence_start = None
                else:
                    if talking:
                        if silence_start is None:
                            silence_start = time.time()
                        elif time.time() - silence_start > SPEECH_PAUSE_THRESHOLD:
                            # Pause detected → transcribe what we have
                            audio_data = b"".join(frames)
                            frames = []
                            talking = False
                            silence_start = None
                            self._transcribe(audio_data, sample_rate, channels)

            stream.stop_stream()
            stream.close()
            pa.terminate()

        except Exception as e:
            self.status_callback(f"⚠ Audio error: {e}", C["warn"])

    def _transcribe(self, raw_audio: bytes, sample_rate: int, channels: int):
        """Send raw audio bytes to Google Speech Recognition."""
        try:
            # Convert to mono if needed
            import audioop
            if channels > 1:
                raw_audio = audioop.tomono(raw_audio, 2, 0.5, 0.5)

            audio_data = sr.AudioData(raw_audio, sample_rate, 2)
            text = self.recognizer.recognize_google(audio_data)
            if text.strip():
                self.status_callback(f'🗣 Heard: "{text[:60]}…"' if len(text) > 60 else f'🗣 Heard: "{text}"', C["live"])
                self.text_queue.put(text)
        except sr.UnknownValueError:
            pass  # Could not understand audio
        except sr.RequestError as e:
            self.status_callback(f"⚠ Speech API error: {e}", C["warn"])
        except Exception as e:
            self.status_callback(f"⚠ Transcription error: {e}", C["warn"])


# ── AI Answer thread ───────────────────────────────────────────────────────────
class AIAnswerThread(threading.Thread):
    """Reads transcribed questions from a queue and queries Gemini for answers."""

    def __init__(self, text_queue: queue.Queue, answer_callback, status_callback, api_key: str):
        super().__init__(daemon=True)
        self.text_queue = text_queue
        self.answer_callback = answer_callback
        self.status_callback = status_callback
        self._stop_event = threading.Event()
        self._configured = False

        if api_key and api_key != "YOUR_GEMINI_API_KEY_HERE":
            try:
                genai.configure(api_key=api_key)
                self.model = genai.GenerativeModel(
                    GEMINI_MODEL,
                    system_instruction=SYSTEM_PROMPT
                )
                self._configured = True
            except Exception as e:
                self.status_callback(f"⚠ Gemini config error: {e}", C["warn"])

    def stop(self):
        self._stop_event.set()
        self.text_queue.put(None)  # unblock the get()

    @property
    def is_configured(self):
        return self._configured

    def run(self):
        if not self._configured:
            return

        while not self._stop_event.is_set():
            try:
                question = self.text_queue.get(timeout=1)
                if question is None:
                    break
                self.status_callback("⚡ Thinking…", C["ai"])
                try:
                    response = self.model.generate_content(question)
                    answer = response.text
                    self.answer_callback(question, answer)
                    self.status_callback("✅ Answer ready", C["accent2"])
                except Exception as e:
                    self.status_callback(f"⚠ AI error: {e}", C["warn"])
            except queue.Empty:
                continue


# ── Sample Q&A data (kept for offline fallback) ────────────────────────────────
DEFAULT_QA = [
    {
        "category": "🐍 Python",
        "questions": [
            {
                "q": "What is a Python decorator?",
                "a": (
                    "A decorator is a function that wraps another function to extend its "
                    "behaviour without modifying it.\n\n"
                    "Example:\n"
                    "  @timer\n"
                    "  def my_func(): ...\n\n"
                    "Equivalent to:  my_func = timer(my_func)\n\n"
                    "Common uses: logging, authentication, caching (@lru_cache), "
                    "timing, retry logic."
                ),
            },
            {
                "q": "GIL — what is it and why does it matter?",
                "a": (
                    "Global Interpreter Lock — a mutex that allows only ONE thread to "
                    "execute Python bytecode at a time inside CPython.\n\n"
                    "Impact:\n"
                    "• CPU-bound threads don't get true parallelism\n"
                    "• I/O-bound threads are fine (GIL is released during I/O)\n\n"
                    "Workarounds:\n"
                    "• multiprocessing (separate processes, no GIL)\n"
                    "• C extensions (NumPy releases GIL)\n"
                    "• Python 3.13+ has experimental no-GIL build"
                ),
            },
        ],
    },
    {
        "category": "⚙️ Data Structures",
        "questions": [
            {
                "q": "BFS vs DFS",
                "a": (
                    "BFS (Breadth-First Search):\n"
                    "  Uses a queue. Explores level by level.\n"
                    "  Best for: shortest path in unweighted graph.\n\n"
                    "DFS (Depth-First Search):\n"
                    "  Uses a stack (or recursion). Goes deep first.\n"
                    "  Best for: cycle detection, topological sort, backtracking."
                ),
            },
        ],
    },
    {
        "category": "🧠 System Design",
        "questions": [
            {
                "q": "How to design a URL shortener?",
                "a": (
                    "Components:\n"
                    "1. API: POST /shorten → returns short URL\n"
                    "2. Encoding: Base62 encode auto-increment ID → 6 chars = 56B combos\n"
                    "3. DB: Map shortCode → originalURL (Redis for speed + SQL for persist)\n"
                    "4. Redirect: GET /:code → 301/302 redirect\n\n"
                    "Scale:\n"
                    "• Cache hot URLs in Redis\n"
                    "• Rate limiting on creation\n"
                    "• Analytics: async writes to Kafka → ClickHouse"
                ),
            },
        ],
    },
    {
        "category": "💼 Behavioural",
        "questions": [
            {
                "q": "Tell me about yourself",
                "a": (
                    "Structure (2 min):\n"
                    "1. PRESENT – current role & main responsibility\n"
                    "2. PAST    – 1-2 key experiences that shaped you\n"
                    "3. FUTURE  – why this role, what you want to grow into\n\n"
                    "Tips:\n"
                    "• Lead with impact, not job description\n"
                    "• Mention a specific achievement with a number\n"
                    "• End by connecting your story to THEIR problem"
                ),
            },
        ],
    },
]


# ── Main App ──────────────────────────────────────────────────────────────────
class InterviewOverlay:
    def __init__(self, qa_data):
        self.qa_data = qa_data
        self.selected_cat = 0
        self.selected_q = 0
        self._drag_x = 0
        self._drag_y = 0
        self._opacity = 0.93
        self._hidden = False

        # Threading
        self._text_queue: queue.Queue = queue.Queue()
        self._audio_thread: AudioCaptureThread = None
        self._ai_thread: AIAnswerThread = None
        self._live_mode = False

        # ── Root window ───────────────────────────────────────────────────────
        self.root = tk.Tk()
        self.root.title("Interview Assistant")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", self._opacity)
        self.root.configure(bg=C["bg"])
        self.root.geometry("900x600+60+60")
        self.root.resizable(True, True)
        self.root.minsize(680, 440)

        self.root.after(200, self._apply_capture_exclusion)
        self._build_ui()
        self._load_category(0)
        self._bind_keys()

        # Prompt for API key on startup if not set
        self.root.after(400, self._check_api_key)

    # ──────────────────────────────────────────────────────────────────────────
    def _apply_capture_exclusion(self):
        self.root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
        if hwnd == 0:
            hwnd = self.root.winfo_id()
        ok = exclude_from_capture(hwnd)
        if ok:
            self._update_status("🛡 Screen capture: BLOCKED", C["accent2"])
        else:
            self._update_status("⚠ Capture exclusion FAILED (Win10 2004+ required)", C["warn"])

    def _check_api_key(self):
        global GEMINI_API_KEY
        if GEMINI_API_KEY == "YOUR_GEMINI_API_KEY_HERE":
            key = simpledialog.askstring(
                "Gemini API Key",
                "Enter your Google Gemini API key to enable Live AI mode:\n"
                "(Get one free at: https://aistudio.google.com/app/apikey)\n\n"
                "Leave blank to use offline Q&A mode only.",
                parent=self.root,
            )
            if key and key.strip():
                GEMINI_API_KEY = key.strip()
                self._update_status("✅ API key set — click 🔴 LIVE AI to start", C["accent2"])
            else:
                self._update_status("ℹ Offline mode — no API key set", C["muted"])

    # ── UI Construction ───────────────────────────────────────────────────────
    def _build_ui(self):
        # ── Title bar ─────────────────────────────────────────────────────────
        self.titlebar = tk.Frame(self.root, bg=C["sidebar"], height=42)
        self.titlebar.pack(fill="x", side="top")
        self.titlebar.pack_propagate(False)

        tk.Label(
            self.titlebar, text="⚡ Interview Assistant",
            bg=C["sidebar"], fg=C["accent"],
            font=("Consolas", 11, "bold"), padx=12
        ).pack(side="left")

        self.status_lbl = tk.Label(
            self.titlebar, text="Applying capture protection…",
            bg=C["sidebar"], fg=C["muted"],
            font=("Consolas", 8)
        )
        self.status_lbl.pack(side="left", padx=6)

        ctrl_frame = tk.Frame(self.titlebar, bg=C["sidebar"])
        ctrl_frame.pack(side="right", padx=8)

        for text, cmd, color in [
            ("−", self._toggle_hide, C["muted"]),
            ("○", self._toggle_opacity, C["accent"]),
            ("×", self._on_close, C["warn"]),
        ]:
            btn = tk.Label(
                ctrl_frame, text=text, bg=C["sidebar"], fg=color,
                font=("Consolas", 13, "bold"), padx=8, pady=4, cursor="hand2"
            )
            btn.pack(side="right")
            btn.bind("<Button-1>", lambda e, c=cmd: c())

        self.titlebar.bind("<ButtonPress-1>", self._drag_start)
        self.titlebar.bind("<B1-Motion>", self._drag_move)

        # ── Tab bar ───────────────────────────────────────────────────────────
        self.tabbar = tk.Frame(self.root, bg=C["card"], height=36)
        self.tabbar.pack(fill="x")
        self.tabbar.pack_propagate(False)

        self.tab_offline_btn = tk.Label(
            self.tabbar, text="📚  Q&A Library",
            bg=C["highlight"], fg=C["accent"],
            font=("Consolas", 9, "bold"), padx=14, pady=8, cursor="hand2"
        )
        self.tab_offline_btn.pack(side="left")
        self.tab_offline_btn.bind("<Button-1>", lambda e: self._switch_tab("offline"))

        self.tab_live_btn = tk.Label(
            self.tabbar, text="🤖  Live AI",
            bg=C["card"], fg=C["muted"],
            font=("Consolas", 9, "bold"), padx=14, pady=8, cursor="hand2"
        )
        self.tab_live_btn.pack(side="left")
        self.tab_live_btn.bind("<Button-1>", lambda e: self._switch_tab("live"))

        # LIVE toggle button
        self.live_toggle_btn = tk.Label(
            self.tabbar, text="🔴  START LIVE AI",
            bg=C["card"], fg=C["live"],
            font=("Consolas", 9, "bold"), padx=14, pady=8, cursor="hand2"
        )
        self.live_toggle_btn.pack(side="right", padx=6)
        self.live_toggle_btn.bind("<Button-1>", lambda e: self._toggle_live())

        # ── Body ──────────────────────────────────────────────────────────────
        self.body = tk.Frame(self.root, bg=C["bg"])
        self.body.pack(fill="both", expand=True)

        self._build_offline_panel()
        self._build_live_panel()

        self._switch_tab("offline")

    # ── Offline Q&A panel ─────────────────────────────────────────────────────
    def _build_offline_panel(self):
        self.offline_panel = tk.Frame(self.body, bg=C["bg"])

        left = tk.Frame(self.offline_panel, bg=C["sidebar"], width=260)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)

        tk.Label(
            left, text="TOPICS", bg=C["sidebar"], fg=C["muted"],
            font=("Consolas", 8, "bold"), pady=8
        ).pack(anchor="w", padx=12)

        self.list_canvas = tk.Canvas(left, bg=C["sidebar"], highlightthickness=0)
        scrollbar = tk.Scrollbar(left, orient="vertical", command=self.list_canvas.yview)
        self.list_frame = tk.Frame(self.list_canvas, bg=C["sidebar"])

        self.list_frame.bind(
            "<Configure>",
            lambda e: self.list_canvas.configure(scrollregion=self.list_canvas.bbox("all"))
        )
        self.list_canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self.list_canvas.configure(yscrollcommand=scrollbar.set)
        self.list_canvas.pack(side="left", fill="both", expand=True, padx=4)
        scrollbar.pack(side="right", fill="y")

        self.cat_labels = []
        self.q_labels = []

        for ci, cat in enumerate(self.qa_data):
            cat_lbl = tk.Label(
                self.list_frame, text=cat["category"],
                bg=C["tag"], fg=C["accent"],
                font=("Consolas", 9, "bold"),
                anchor="w", padx=10, pady=4, cursor="hand2"
            )
            cat_lbl.pack(fill="x", pady=(8, 1), padx=6)
            cat_lbl.bind("<Button-1>", lambda e, ci=ci: self._load_category(ci))
            self.cat_labels.append(cat_lbl)

            for qi, qdata in enumerate(cat["questions"]):
                short = qdata["q"] if len(qdata["q"]) <= 36 else qdata["q"][:34] + "…"
                q_lbl = tk.Label(
                    self.list_frame, text=f"  {short}",
                    bg=C["sidebar"], fg=C["text"],
                    font=("Consolas", 8),
                    anchor="w", padx=10, pady=5,
                    cursor="hand2", wraplength=230, justify="left"
                )
                q_lbl.pack(fill="x", padx=6)
                q_lbl.bind("<Button-1>", lambda e, ci=ci, qi=qi: self._select_question(ci, qi))
                q_lbl.bind("<Enter>", lambda e, w=q_lbl: w.configure(bg=C["highlight"]))
                q_lbl.bind(
                    "<Leave>",
                    lambda e, w=q_lbl, ci=ci, qi=qi: w.configure(
                        bg=C["highlight"] if (self.selected_cat == ci and self.selected_q == qi) else C["sidebar"]
                    )
                )
                self.q_labels.append((ci, qi, q_lbl))

        right = tk.Frame(self.offline_panel, bg=C["answer_bg"])
        right.pack(side="right", fill="both", expand=True)

        self.q_header = tk.Label(
            right, text="",
            bg=C["card"], fg=C["text"],
            font=("Consolas", 11, "bold"),
            anchor="w", padx=16, pady=12,
            wraplength=560, justify="left"
        )
        self.q_header.pack(fill="x")

        nav = tk.Frame(right, bg=C["answer_bg"])
        nav.pack(fill="x", padx=12, pady=4)

        tk.Button(nav, text="◀ Prev", command=self._prev_q,
                  bg=C["card"], fg=C["muted"], font=("Consolas", 8),
                  relief="flat", activebackground=C["highlight"],
                  activeforeground=C["accent"], padx=8, pady=3, cursor="hand2"
                  ).pack(side="left", padx=2)

        tk.Button(nav, text="Next ▶", command=self._next_q,
                  bg=C["card"], fg=C["muted"], font=("Consolas", 8),
                  relief="flat", activebackground=C["highlight"],
                  activeforeground=C["accent"], padx=8, pady=3, cursor="hand2"
                  ).pack(side="left", padx=2)

        self.counter_lbl = tk.Label(nav, text="", bg=C["answer_bg"],
                                    fg=C["muted"], font=("Consolas", 8))
        self.counter_lbl.pack(side="left", padx=10)

        tk.Label(nav, text="Ctrl+↑↓ navigate  |  Ctrl+H hide",
                 bg=C["answer_bg"], fg=C["muted"], font=("Consolas", 7)
                 ).pack(side="right")

        answer_frame = tk.Frame(right, bg=C["answer_bg"])
        answer_frame.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        self.answer_text = tk.Text(
            answer_frame,
            bg=C["answer_bg"], fg=C["text"],
            font=("Consolas", 10),
            relief="flat", bd=0, wrap="word", padx=8, pady=8,
            state="disabled", cursor="arrow",
            insertbackground=C["accent"],
            selectbackground=C["highlight"],
        )
        yscroll = tk.Scrollbar(answer_frame, orient="vertical", command=self.answer_text.yview)
        self.answer_text.configure(yscrollcommand=yscroll.set)
        yscroll.pack(side="right", fill="y")
        self.answer_text.pack(fill="both", expand=True)

        self.answer_text.tag_configure("heading",  foreground=C["accent"],  font=("Consolas", 10, "bold"))
        self.answer_text.tag_configure("bullet",   foreground=C["accent2"])
        self.answer_text.tag_configure("code",     foreground="#d2a8ff",    font=("Consolas", 10))
        self.answer_text.tag_configure("muted",    foreground=C["muted"])
        self.answer_text.tag_configure("tick",     foreground=C["accent2"])
        self.answer_text.tag_configure("warn",     foreground=C["warn"])

    # ── Live AI panel ─────────────────────────────────────────────────────────
    def _build_live_panel(self):
        self.live_panel = tk.Frame(self.body, bg=C["bg"])

        # Heard question
        heard_label = tk.Label(
            self.live_panel, text="HEARD QUESTION",
            bg=C["bg"], fg=C["muted"], font=("Consolas", 7, "bold"), anchor="w", padx=16, pady=4
        )
        heard_label.pack(fill="x", pady=(8, 2))

        heard_frame = tk.Frame(self.live_panel, bg=C["card"], padx=12, pady=8)
        heard_frame.pack(fill="x", padx=12, pady=(0, 8))

        self.heard_text = tk.Label(
            heard_frame, text="🎙 Waiting to hear a question…",
            bg=C["card"], fg=C["live"],
            font=("Consolas", 10), anchor="w", wraplength=840, justify="left"
        )
        self.heard_text.pack(fill="x")

        sep = tk.Frame(self.live_panel, bg=C["border"], height=1)
        sep.pack(fill="x", padx=12, pady=2)

        # AI answer
        ai_label = tk.Label(
            self.live_panel, text="AI SUGGESTED ANSWER",
            bg=C["bg"], fg=C["muted"], font=("Consolas", 7, "bold"), anchor="w", padx=16, pady=4
        )
        ai_label.pack(fill="x", pady=(4, 2))

        ai_frame = tk.Frame(self.live_panel, bg=C["answer_bg"])
        ai_frame.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        self.ai_answer_text = tk.Text(
            ai_frame,
            bg=C["answer_bg"], fg=C["text"],
            font=("Consolas", 10),
            relief="flat", bd=0, wrap="word", padx=8, pady=8,
            state="disabled", cursor="arrow",
            insertbackground=C["accent"],
            selectbackground=C["highlight"],
        )
        ai_yscroll = tk.Scrollbar(ai_frame, orient="vertical", command=self.ai_answer_text.yview)
        self.ai_answer_text.configure(yscrollcommand=ai_yscroll.set)
        ai_yscroll.pack(side="right", fill="y")
        self.ai_answer_text.pack(fill="both", expand=True)

        self.ai_answer_text.tag_configure("heading",  foreground=C["accent"],  font=("Consolas", 10, "bold"))
        self.ai_answer_text.tag_configure("bullet",   foreground=C["accent2"])
        self.ai_answer_text.tag_configure("code",     foreground="#d2a8ff",    font=("Consolas", 10))
        self.ai_answer_text.tag_configure("thinking", foreground=C["ai"])
        self.ai_answer_text.tag_configure("tick",     foreground=C["accent2"])

        # Hint bar
        hint = tk.Label(
            self.live_panel,
            text="💡 Live AI listens to your speakers/headphones and auto-answers interview questions",
            bg=C["card"], fg=C["muted"], font=("Consolas", 8), pady=6
        )
        hint.pack(fill="x", side="bottom")

    # ── Tab switching ─────────────────────────────────────────────────────────
    def _switch_tab(self, tab: str):
        self._current_tab = tab
        if tab == "offline":
            self.live_panel.pack_forget()
            self.offline_panel.pack(fill="both", expand=True)
            self.tab_offline_btn.configure(bg=C["highlight"], fg=C["accent"])
            self.tab_live_btn.configure(bg=C["card"], fg=C["muted"])
        else:
            self.offline_panel.pack_forget()
            self.live_panel.pack(fill="both", expand=True)
            self.tab_live_btn.configure(bg=C["highlight"], fg=C["accent"])
            self.tab_offline_btn.configure(bg=C["card"], fg=C["muted"])

    # ── Live AI toggle ────────────────────────────────────────────────────────
    def _toggle_live(self):
        if not self._live_mode:
            self._start_live()
        else:
            self._stop_live()

    def _start_live(self):
        global GEMINI_API_KEY
        if GEMINI_API_KEY == "YOUR_GEMINI_API_KEY_HERE":
            self._check_api_key()
            if GEMINI_API_KEY == "YOUR_GEMINI_API_KEY_HERE":
                messagebox.showwarning("No API Key", "Please provide a Gemini API key to use Live AI mode.")
                return

        self._live_mode = True
        self.live_toggle_btn.configure(text="🟢  STOP LIVE AI", fg=C["accent2"])
        self._switch_tab("live")
        self._update_status("🚀 Starting audio capture…", C["live"])

        # Clear previous AI answer
        self._set_ai_answer("⏳ Starting up… speak in your interview call.\n\nI'll automatically detect questions and generate answers here.")

        # Start audio capture thread
        self._audio_thread = AudioCaptureThread(self._text_queue, self._safe_status)
        self._audio_thread.start()

        # Start AI answer thread
        self._ai_thread = AIAnswerThread(
            self._text_queue,
            self._on_ai_answer,
            self._safe_status,
            GEMINI_API_KEY
        )
        self._ai_thread.start()

        if not self._ai_thread.is_configured:
            self._update_status("⚠ AI not configured — check API key", C["warn"])

    def _stop_live(self):
        self._live_mode = False
        self.live_toggle_btn.configure(text="🔴  START LIVE AI", fg=C["live"])
        self._update_status("⏹ Live AI stopped", C["muted"])

        if self._audio_thread:
            self._audio_thread.stop()
            self._audio_thread = None

        if self._ai_thread:
            self._ai_thread.stop()
            self._ai_thread = None

    # ── AI answer callback (called from background thread) ────────────────────
    def _on_ai_answer(self, question: str, answer: str):
        self.root.after(0, self._update_live_ui, question, answer)

    def _update_live_ui(self, question: str, answer: str):
        # Update heard question
        q_display = question if len(question) <= 120 else question[:117] + "…"
        self.heard_text.configure(text=f'🗣 "{q_display}"')
        # Update AI answer
        self._set_ai_answer(answer)

    def _set_ai_answer(self, text: str):
        self.ai_answer_text.configure(state="normal")
        self.ai_answer_text.delete("1.0", "end")
        self._insert_highlighted_to(self.ai_answer_text, text)
        self.ai_answer_text.configure(state="disabled")
        self.ai_answer_text.yview_moveto(0)

    # ── Status helpers ────────────────────────────────────────────────────────
    def _safe_status(self, msg: str, color: str):
        """Thread-safe status update."""
        self.root.after(0, self._update_status, msg, color)

    def _update_status(self, msg: str, color: str):
        self.status_lbl.configure(text=msg, fg=color)

    # ── Offline Q&A ───────────────────────────────────────────────────────────
    def _load_category(self, ci):
        self.selected_cat = ci
        self.selected_q = 0
        self._render_answer()

    def _select_question(self, ci, qi):
        self.selected_cat = ci
        self.selected_q = qi
        self._render_answer()

    def _render_answer(self):
        ci = self.selected_cat
        qi = self.selected_q
        if ci >= len(self.qa_data):
            return
        cat = self.qa_data[ci]
        if qi >= len(cat["questions"]):
            qi = 0
            self.selected_q = 0
        qdata = cat["questions"][qi]

        self.q_header.configure(text=qdata["q"])
        total = len(cat["questions"])
        self.counter_lbl.configure(text=f"{qi+1} / {total}")

        for (c, q, lbl) in self.q_labels:
            if c == ci and q == qi:
                lbl.configure(bg=C["highlight"], fg=C["accent"])
            else:
                lbl.configure(bg=C["sidebar"], fg=C["text"])

        self.answer_text.configure(state="normal")
        self.answer_text.delete("1.0", "end")
        self._insert_highlighted_to(self.answer_text, qdata["a"])
        self.answer_text.configure(state="disabled")
        self.answer_text.yview_moveto(0)

    def _insert_highlighted_to(self, widget: tk.Text, text: str):
        """Insert text with basic syntax highlighting into the given Text widget."""
        for line in text.split("\n"):
            stripped = line.strip()
            if stripped.startswith("#"):
                widget.insert("end", line + "\n", "heading")
            elif stripped.startswith(("•", "-", "*")):
                widget.insert("end", line + "\n", "bullet")
            elif stripped.startswith("✓"):
                widget.insert("end", line + "\n", "tick")
            elif stripped.startswith("⚠"):
                widget.insert("end", line + "\n", "warn")
            elif ":" in stripped and len(stripped) < 50 and stripped.endswith(":"):
                widget.insert("end", line + "\n", "heading")
            elif stripped.startswith(("def ", "class ")):
                widget.insert("end", line + "\n", "code")
            else:
                parts = line.split("`")
                for i, part in enumerate(parts):
                    tag = "code" if i % 2 == 1 else ""
                    widget.insert("end", part, tag)
                widget.insert("end", "\n")

    # ── Navigation ────────────────────────────────────────────────────────────
    def _next_q(self):
        cat = self.qa_data[self.selected_cat]
        if self.selected_q < len(cat["questions"]) - 1:
            self.selected_q += 1
        else:
            self.selected_cat = (self.selected_cat + 1) % len(self.qa_data)
            self.selected_q = 0
        self._render_answer()

    def _prev_q(self):
        if self.selected_q > 0:
            self.selected_q -= 1
        else:
            self.selected_cat = (self.selected_cat - 1) % len(self.qa_data)
            self.selected_q = len(self.qa_data[self.selected_cat]["questions"]) - 1
        self._render_answer()

    # ── Window controls ───────────────────────────────────────────────────────
    def _on_close(self):
        self._stop_live()
        self.root.destroy()

    def _toggle_hide(self):
        if self._hidden:
            self.root.deiconify()
            self._hidden = False
        else:
            self.root.withdraw()
            self._hidden = True

    def _toggle_opacity(self):
        levels = [0.93, 0.75, 0.50, 0.30]
        current = round(self._opacity, 2)
        idx = 0
        for i, lv in enumerate(levels):
            if abs(current - lv) < 0.05:
                idx = (i + 1) % len(levels)
                break
        self._opacity = levels[idx]
        self.root.attributes("-alpha", self._opacity)

    # ── Dragging ──────────────────────────────────────────────────────────────
    def _drag_start(self, event):
        self._drag_x = event.x_root - self.root.winfo_x()
        self._drag_y = event.y_root - self.root.winfo_y()

    def _drag_move(self, event):
        x = event.x_root - self._drag_x
        y = event.y_root - self._drag_y
        self.root.geometry(f"+{x}+{y}")

    # ── Keyboard shortcuts ────────────────────────────────────────────────────
    def _bind_keys(self):
        self.root.bind("<Control-Down>",  lambda e: self._next_q())
        self.root.bind("<Control-Up>",    lambda e: self._prev_q())
        self.root.bind("<Control-h>",     lambda e: self._toggle_hide())
        self.root.bind("<Control-H>",     lambda e: self._toggle_hide())
        self.root.bind("<Right>",         lambda e: self._next_q())
        self.root.bind("<Left>",          lambda e: self._prev_q())
        self.root.bind("<Escape>",        lambda e: self._toggle_hide())
        self.root.bind("<Control-l>",     lambda e: self._toggle_live())

    def run(self):
        self.root.mainloop()


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = InterviewOverlay(DEFAULT_QA)
    app.run()
