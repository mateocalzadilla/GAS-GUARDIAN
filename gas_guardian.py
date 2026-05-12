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
