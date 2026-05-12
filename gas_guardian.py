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
