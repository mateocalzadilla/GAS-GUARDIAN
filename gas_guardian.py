"""
Gas Guardian - Dashboard Familiar
Group 05: Mateo Calzadilla Batres · Tomás Esquivel Estrada · Carlos Lucas Caballero Sueldo

Requirements:
    pip install pyserial matplotlib

Usage:
    python gas_guardian.py --port COM6        (Windows)
    python gas_guardian.py --port /dev/ttyUSB0  (Linux/Mac)
    python gas_guardian.py --demo              (sin Arduino, datos simulados)
"""

import argparse
import csv
import math
import queue
import random
import threading
import time
from collections import deque
from datetime import datetime
import tkinter as tk
from tkinter import messagebox

import serial
import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

# ── Paleta ────────────────────────────────────────────────────────
BG          = "#F7F8FA"       # fondo principal
CARD        = "#FFFFFF"       # tarjetas
CARD_BORDER = "#E8ECF0"       # borde tarjeta
TEXT_DARK   = "#1A1D23"       # texto principal
TEXT_MID    = "#6B7280"       # texto secundario
TEXT_LIGHT  = "#9CA3AF"       # texto sutil
ACCENT      = "#2563EB"       # azul principal
SAFE_C      = "#16A34A"       # verde seguro
WARN_C      = "#D97706"       # ámbar warning
DANG_C      = "#DC2626"       # rojo danger
ESCL_C      = "#7C3AED"       # púrpura escalation

# ── Umbrales en ppm ───────────────────────────────────────────────
CO_WARNING_PPM = 50.0
CO_DANGER_PPM  = 200.0

# ── Config ────────────────────────────────────────────────────────
BAUD_RATE    = 9600
PLOT_WINDOW  = 150     # ~5 min de historia
ROLL_WINDOW  = 30      # media móvil ~60 s

# Columnas que envía el Arduino
# CO_RAW,CO_PPM,TEMP_DHT,HUM_DHT,MOTION,ALARM,LAT,LON
COLUMNS = ["CO_RAW", "CO_PPM", "TEMP_DHT", "HUM_DHT",
           "MOTION", "ALARM", "LAT", "LON"]

# ── Estado global ─────────────────────────────────────────────────
data_queue   = queue.Queue()
co_history   = deque(maxlen=PLOT_WINDOW)
co_roll      = deque(maxlen=ROLL_WINDOW)
ts_history   = deque(maxlen=PLOT_WINDOW)
incidents    = []
danger_count = 0


# ─────────────────────────────────────────────────────────────────
# Serial reader
# ─────────────────────────────────────────────────────────────────
def serial_reader(port: str, stop_event: threading.Event):
    try:
        ser = serial.Serial(port, BAUD_RATE, timeout=2)
        time.sleep(2)
        header_skipped = False
        while not stop_event.is_set():
            raw = ser.readline().decode("utf-8", errors="replace").strip()
            if not raw:
                continue
            if not header_skipped:
                header_skipped = True
                continue
            data_queue.put(raw)
    except serial.SerialException as exc:
        data_queue.put(f"ERROR:{exc}")


def demo_reader(stop_event: threading.Event):
    """Genera datos simulados para presentación sin Arduino."""
    t = 0
    while not stop_event.is_set():
        t += 1
        co_raw = int(310 + 40 * math.sin(t / 20) + random.gauss(0, 5))
        co_ppm = round(25 + 30 * math.sin(t / 20) + random.gauss(0, 2), 1)
        temp   = round(22.5 + 0.5 * math.sin(t / 50), 1)
        hum    = round(45.0 + 3 * math.cos(t / 40), 1)
        motion = 1 if (t % 30 < 5) else 0
        alarm  = 0
        if co_ppm >= CO_DANGER_PPM:
            alarm = 2
        elif co_ppm >= CO_WARNING_PPM:
            alarm = 1
        line = f"{co_raw},{co_ppm},{temp},{hum},{motion},{alarm},0.000000,0.000000"
        data_queue.put(line)
        time.sleep(2)


# ─────────────────────────────────────────────────────────────────
# Parser
# ─────────────────────────────────────────────────────────────────
def parse_line(raw: str) -> dict | None:
    parts = raw.split(",")
    if len(parts) != len(COLUMNS):
        return None
    try:
        return {
            "timestamp": datetime.now(),
            "CO_RAW":    int(parts[0]),
            "CO_PPM":    float(parts[1]),
            "TEMP_DHT":  float(parts[2]),
            "HUM_DHT":   float(parts[3]),
            "MOTION":    int(parts[4]),
            "ALARM":     int(parts[5]),
            "LAT":       float(parts[6]),
            "LON":       float(parts[7]),
        }
    except (ValueError, IndexError):
        return None


def alarm_label(code: int) -> str:
    return ["SAFE", "WARNING", "DANGER", "ESCALATION"][max(0, min(code, 3))]


def alarm_color(code: int) -> str:
    return [SAFE_C, WARN_C, DANG_C, ESCL_C][max(0, min(code, 3))]


# ─────────────────────────────────────────────────────────────────
# Helper visual
# ─────────────────────────────────────────────────────────────────
def rounded_rect(canvas, x1, y1, x2, y2, r=16, **kwargs):
    """Dibuja un rectángulo con esquinas redondeadas en un Canvas."""
    pts = [
        x1+r, y1,   x2-r, y1,
        x2,   y1,   x2,   y1+r,
        x2,   y2-r, x2,   y2,
        x2-r, y2,   x1+r, y2,
        x1,   y2,   x1,   y2-r,
        x1,   y1+r, x1,   y1,
        x1+r, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kwargs)


# ─────────────────────────────────────────────────────────────────
# Aplicación principal
# ─────────────────────────────────────────────────────────────────
class GasGuardianApp:
    def __init__(self, root: tk.Tk, port: str, demo: bool = False):
        self.root       = root
        self.port       = port
        self.demo       = demo
        self.stop_event = threading.Event()
        self.logging_active  = False
        self.csv_writer      = None
        self.csv_file        = None
        self.danger_count    = 0
        self.alert_shown     = False
        self.emergency_win   = None

        root.title("Gas Guardian")
        root.configure(bg=BG)
        root.geometry("1100x680")
        root.resizable(True, True)
        root.minsize(900, 580)

        self._build_ui()

    # ── Construcción de UI ────────────────────────────────────────
    def _build_ui(self):
        root = self.root

        # ── Barra superior ───────────────────────────────────────
        top = tk.Frame(root, bg=BG, pady=0)
        top.pack(fill="x", padx=24, pady=(18, 0))

        logo_f = tk.Frame(top, bg=BG)
        logo_f.pack(side="left")
        tk.Label(logo_f, text="Gas Guardian",
                 font=("Helvetica", 22, "bold"),
                 bg=BG, fg=TEXT_DARK).pack(side="left")
        tk.Label(logo_f, text="  Monitor de calidad del aire",
                 font=("Helvetica", 12),
                 bg=BG, fg=TEXT_MID).pack(side="left", padx=(4, 0), pady=(6, 0))

        clock_f = tk.Frame(top, bg=BG)
        clock_f.pack(side="right")
        self.lbl_time = tk.Label(clock_f, text="",
                                 font=("Helvetica", 28, "bold"),
                                 bg=BG, fg=TEXT_DARK)
        self.lbl_time.pack(anchor="e")
        self.lbl_date = tk.Label(clock_f, text="",
                                 font=("Helvetica", 12),
                                 bg=BG, fg=TEXT_MID)
        self.lbl_date.pack(anchor="e")

        tk.Frame(root, bg=CARD_BORDER, height=1).pack(fill="x", padx=24, pady=(12, 0))

        # ── Fila de tarjetas métricas ─────────────────────────────
        metrics = tk.Frame(root, bg=BG)
        metrics.pack(fill="x", padx=24, pady=14)
        metrics.columnconfigure((0, 1, 2, 3), weight=1, uniform="col")

        self.co_card = self._metric_card(
            metrics, row=0, col=0,
            label="Monóxido de Carbono", sublabel="ppm en el ambiente",
            value="—", unit="ppm", icon="💨", accent=SAFE_C
        )
        self.temp_card = self._metric_card(
            metrics, row=0, col=1,
            label="Temperatura", sublabel="sensor DHT11",
            value="—", unit="°C", icon="🌡", accent=ACCENT
        )
        self.hum_card = self._metric_card(
            metrics, row=0, col=2,
            label="Humedad", sublabel="sensor DHT11",
            value="—", unit="%", icon="💧", accent=ACCENT
        )
        self.motion_card = self._metric_card(
            metrics, row=0, col=3,
            label="Presencia", sublabel="sensor PIR",
            value="—", unit="", icon="🚶", accent=ACCENT
        )

    # ── Tarjeta de métrica ────────────────────────────────────────
    def _metric_card(self, parent, row, col, label, sublabel,
                     value, unit, icon, accent):
        outer = tk.Frame(parent, bg=CARD, bd=0,
                         highlightthickness=1,
                         highlightbackground=CARD_BORDER)
        outer.grid(row=row, column=col, sticky="nsew",
                   padx=(0, 10) if col < 3 else 0, pady=0, ipady=8)

        tk.Label(outer, text=icon, font=("Helvetica", 20),
                 bg=CARD, fg=accent).pack(pady=(12, 2))

        lbl_val = tk.Label(outer, text=value,
                           font=("Helvetica", 28, "bold"),
                           bg=CARD, fg=TEXT_DARK)
        lbl_val.pack()

        tk.Label(outer, text=unit,
                 font=("Helvetica", 10),
                 bg=CARD, fg=TEXT_MID).pack()

        tk.Label(outer, text=label,
                 font=("Helvetica", 9, "bold"),
                 bg=CARD, fg=TEXT_DARK).pack(pady=(6, 0))

        tk.Label(outer, text=sublabel,
                 font=("Helvetica", 8),
                 bg=CARD, fg=TEXT_LIGHT).pack(pady=(0, 10))

        return lbl_val

    def _build_chart_and_status(self):
        """Builds the live CO chart, status panel, action buttons, and incident log."""
        root = self.root

        # ── Fila central: gráfica + panel de estado ───────────────
        mid = tk.Frame(root, bg=BG)
        mid.pack(fill="both", expand=True, padx=24, pady=(0, 8))
        mid.columnconfigure(0, weight=3)
        mid.columnconfigure(1, weight=1)
        mid.rowconfigure(0, weight=1)

        # Gráfica CO
        graph_outer = tk.Frame(mid, bg=CARD, bd=0, highlightthickness=1,
                               highlightbackground=CARD_BORDER)
        graph_outer.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        graph_header = tk.Frame(graph_outer, bg=CARD, pady=8)
        graph_header.pack(fill="x", padx=14)
        tk.Label(graph_header, text="Nivel de CO — últimos 5 minutos",
                 font=("Helvetica", 11, "bold"),
                 bg=CARD, fg=TEXT_DARK).pack(side="left")
        self.lbl_co_status = tk.Label(graph_header, text="● SEGURO",
                                      font=("Helvetica", 11, "bold"),
                                      bg=CARD, fg=SAFE_C)
        self.lbl_co_status.pack(side="right")

        fig, self.ax = plt.subplots(figsize=(6, 2.8))
        fig.patch.set_facecolor(CARD)
        self.ax.set_facecolor("#F9FAFB")
        self.ax.spines["top"].set_visible(False)
        self.ax.spines["right"].set_visible(False)
        self.ax.spines["left"].set_color(CARD_BORDER)
        self.ax.spines["bottom"].set_color(CARD_BORDER)
        self.ax.tick_params(colors=TEXT_LIGHT, labelsize=8)
        self.ax.set_ylabel("ppm CO", color=TEXT_MID, fontsize=8)

        self.line_raw, = self.ax.plot([], [], color=ACCENT,
                                      lw=1.5, alpha=0.6, label="CO raw")
        self.line_avg, = self.ax.plot([], [], color=TEXT_DARK,
                                      lw=2.0, label="Media 60 s")
        self.ax.axhline(CO_WARNING_PPM, color=WARN_C, ls="--",
                        lw=1.0, alpha=0.7, label=f"Alerta {CO_WARNING_PPM} ppm")
        self.ax.axhline(CO_DANGER_PPM,  color=DANG_C, ls="--",
                        lw=1.0, alpha=0.7, label=f"Peligro {CO_DANGER_PPM} ppm")
        self.ax.legend(fontsize=7, framealpha=0.6, loc="upper left")
        fig.tight_layout(pad=1.4)

        self.canvas_fig = FigureCanvasTkAgg(fig, master=graph_outer)
        self.canvas_fig.get_tk_widget().pack(fill="both", expand=True,
                                             padx=8, pady=(0, 8))
        self.fig = fig

        # Panel derecho — estado + acciones
        right = tk.Frame(mid, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(0, weight=1)
        right.rowconfigure(1, weight=0)

        self.status_card = tk.Frame(right, bg=SAFE_C, bd=0)
        self.status_card.grid(row=0, column=0, sticky="nsew", pady=(0, 8))

        self.lbl_status_icon = tk.Label(self.status_card, text="✅",
                                        font=("Helvetica", 40),
                                        bg=SAFE_C, fg="white")
        self.lbl_status_icon.pack(expand=True, pady=(20, 4))

        self.lbl_status_main = tk.Label(self.status_card, text="SEGURO",
                                        font=("Helvetica", 20, "bold"),
                                        bg=SAFE_C, fg="white")
        self.lbl_status_main.pack()

        self.lbl_status_sub = tk.Label(self.status_card,
                                       text="Aire en buen estado",
                                       font=("Helvetica", 10),
                                       bg=SAFE_C, fg="white",
                                       wraplength=160, justify="center")
        self.lbl_status_sub.pack(pady=(4, 20))

        # Botones de acción
        actions = tk.Frame(right, bg=BG)
        actions.grid(row=1, column=0, sticky="ew")

        self.log_btn = tk.Button(actions,
                                 text="⏺  Iniciar registro",
                                 command=self._toggle_logging,
                                 bg=ACCENT, fg="white",
                                 font=("Helvetica", 10, "bold"),
                                 relief="flat", bd=0,
                                 padx=12, pady=9, cursor="hand2",
                                 activebackground="#1D4ED8",
                                 activeforeground="white")
        self.log_btn.pack(fill="x", pady=(0, 6))

        tk.Button(actions,
                  text="📋  Exportar incidentes",
                  command=self._export_csv,
                  bg=CARD, fg=TEXT_DARK,
                  font=("Helvetica", 10),
                  relief="flat", bd=0,
                  highlightthickness=1,
                  highlightbackground=CARD_BORDER,
                  padx=12, pady=8, cursor="hand2"
                  ).pack(fill="x", pady=(0, 6))

        tk.Button(actions,
                  text="🚨  Llamar emergencias",
                  command=self._show_emergency,
                  bg="#FEF2F2", fg=DANG_C,
                  font=("Helvetica", 10, "bold"),
                  relief="flat", bd=0,
                  highlightthickness=1,
                  highlightbackground=DANG_C,
                  padx=12, pady=8, cursor="hand2"
                  ).pack(fill="x", pady=(0, 6))

        # ── Barra inferior — log de incidentes ───────────────────
        bot = tk.Frame(root, bg=CARD, bd=0,
                       highlightthickness=1, highlightbackground=CARD_BORDER)
        bot.pack(fill="x", padx=24, pady=(0, 16))

        bot_header = tk.Frame(bot, bg=CARD, pady=6)
        bot_header.pack(fill="x", padx=12)
        tk.Label(bot_header, text="Registro de incidentes",
                 font=("Helvetica", 10, "bold"),
                 bg=CARD, fg=TEXT_DARK).pack(side="left")

        log_inner = tk.Frame(bot, bg=CARD)
        log_inner.pack(fill="x", padx=12, pady=(0, 8))

        sb = tk.Scrollbar(log_inner, orient="vertical")
        sb.pack(side="right", fill="y")
        self.incident_list = tk.Listbox(
            log_inner, yscrollcommand=sb.set,
            bg=CARD, fg=TEXT_MID,
            font=("Courier", 8),
            height=3,
            selectmode="none",
            relief="flat", bd=0,
            highlightthickness=0,
        )
        self.incident_list.pack(fill="x", expand=True)
        sb.config(command=self.incident_list.yview)

        self.lbl_no_incidents = tk.Label(log_inner,
                                         text="Sin incidentes registrados.",
                                         font=("Helvetica", 9),
                                         bg=CARD, fg=TEXT_LIGHT)
        self.lbl_no_incidents.pack()
