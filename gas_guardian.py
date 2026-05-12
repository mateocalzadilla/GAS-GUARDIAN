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

    # ── Reloj ─────────────────────────────────────────────────────
    def _tick_clock(self):
        now = datetime.now()
        DAYS_ES = ["Lunes", "Martes", "Miércoles",
                   "Jueves", "Viernes", "Sábado", "Domingo"]
        MONTHS_ES = ["enero", "febrero", "marzo", "abril", "mayo",
                     "junio", "julio", "agosto", "septiembre",
                     "octubre", "noviembre", "diciembre"]
        day_name = DAYS_ES[now.weekday()]
        month    = MONTHS_ES[now.month - 1]
        self.lbl_time.config(text=now.strftime("%H:%M:%S"))
        self.lbl_date.config(
            text=f"{day_name}, {now.day} de {month} de {now.year}"
        )
        self.root.after(1000, self._tick_clock)

    # ── Hilo lector ───────────────────────────────────────────────
    def _start_reader(self):
        target = demo_reader if self.demo else serial_reader
        args   = (self.stop_event,) if self.demo else (self.port, self.stop_event)
        t = threading.Thread(target=target, args=args, daemon=True)
        t.start()

    # ── Polling de cola ───────────────────────────────────────────
    def _poll_queue(self):
        try:
            while True:
                raw = data_queue.get_nowait()
                if isinstance(raw, str) and raw.startswith("ERROR:"):
                    messagebox.showerror("Error de conexión", raw[6:])
                    break
                record = parse_line(raw)
                if record:
                    self._process_record(record)
        except queue.Empty:
            pass
        self.root.after(200, self._poll_queue)

    # ── Procesar muestra ──────────────────────────────────────────
    def _process_record(self, rec: dict):
        global danger_count, incidents

        ppm = rec["CO_PPM"]
        co_history.append(ppm)
        co_roll.append(ppm)
        ts_history.append(rec["timestamp"])
        avg = sum(co_roll) / len(co_roll)

        alarm   = rec["ALARM"]
        status  = alarm_label(alarm)
        color   = alarm_color(alarm)

        if alarm >= 2:
            self.danger_count += 1
        else:
            self.danger_count = 0
            self.alert_shown  = False

        # Tarjeta CO
        self.co_card.config(text=f"{ppm:.1f}", fg=color)

        # Otras métricas
        self.temp_card.config(text=f"{rec['TEMP_DHT']:.1f}")
        self.hum_card.config(text=f"{rec['HUM_DHT']:.0f}")
        self.motion_card.config(
            text="Sí" if rec["MOTION"] else "No",
            fg=WARN_C if rec["MOTION"] else TEXT_MID
        )

        # Panel de estado
        STATUS_META = {
            "SAFE":       ("✅", "SEGURO",     "Aire en buen estado"),
            "WARNING":    ("⚠️",  "ALERTA",     f"CO elevado: {ppm:.0f} ppm\nVentila el ambiente"),
            "DANGER":     ("🚨", "PELIGRO",    f"CO alto: {ppm:.0f} ppm\nSal del lugar ahora"),
            "ESCALATION": ("💀", "EMERGENCIA", f"CO crítico prolongado\nLlama al 112 ahora"),
        }
        icon, main_text, sub_text = STATUS_META[status]
        self.lbl_status_icon.config(text=icon, bg=color)
        self.lbl_status_main.config(text=main_text, bg=color)
        self.lbl_status_sub.config(text=sub_text, bg=color)
        self.status_card.config(bg=color)
        self.lbl_co_status.config(text=f"● {status}", fg=color)

        # Incidentes
        if alarm >= 2 and self.danger_count == 1:
            ts_str = rec["timestamp"].strftime("%H:%M:%S")
            lat, lon = rec["LAT"], rec["LON"]
            loc = f"{lat:.5f}, {lon:.5f}" if lat != 0.0 else "sin GPS"
            msg = f"{ts_str}  |  {status}  |  {ppm:.1f} ppm  |  {loc}"
            incidents.append({
                "timestamp": ts_str,
                "ppm": ppm, "status": status,
                "lat": lat, "lon": lon
            })
            self.incident_list.insert(tk.END, msg)
            self.incident_list.see(tk.END)
            self.lbl_no_incidents.pack_forget()

        if alarm == 3 and not self.alert_shown:
            self.alert_shown = True
            self._show_emergency(auto=True)

        # Gráfica
        xs = list(range(len(co_history)))
        self.line_raw.set_data(xs, list(co_history))
        offset = len(co_history) - len(co_roll)
        avg_xs = list(range(offset, offset + len(co_roll)))
        self.line_avg.set_data(avg_xs, list(co_roll))
        self.ax.set_xlim(max(0, len(co_history) - PLOT_WINDOW), len(co_history) + 1)
        top_val = max(CO_DANGER_PPM + 50, max(co_history) + 20) if co_history else 300
        self.ax.set_ylim(0, top_val)
        bg_color = {
            "SAFE":       "#F9FAFB",
            "WARNING":    "#FFFBEB",
            "DANGER":     "#FEF2F2",
            "ESCALATION": "#F5F3FF",
        }.get(status, "#F9FAFB")
        self.ax.set_facecolor(bg_color)
        self.canvas_fig.draw_idle()

        # Log CSV
        if self.logging_active and self.csv_writer:
            self.csv_writer.writerow({
                **rec,
                "timestamp": rec["timestamp"].isoformat(timespec="seconds"),
                "CO_AVG_PPM": f"{avg:.1f}",
                "STATUS": status
            })
            self.csv_file.flush()

    # ── Obtener ubicación por IP ───────────────────────────────────
    def _fetch_location(self, lbl_coords, lbl_maps, btn_maps):
        try:
            import urllib.request, json
            with urllib.request.urlopen(
                "http://ip-api.com/json/?fields=lat,lon,city,regionName,country",
                timeout=5
            ) as r:
                data = json.loads(r.read())
            lat  = data.get("lat", 0)
            lon  = data.get("lon", 0)
            city = data.get("city", "")
            region = data.get("regionName", "")
            coords_text = f"{lat:.5f}, {lon:.5f}"
            place_text  = f"{city}, {region}"
            maps_url    = f"https://www.google.com/maps?q={lat},{lon}"

            def update():
                lbl_coords.config(text=coords_text)
                lbl_maps.config(text=f"📍 {place_text}")
                btn_maps.config(
                    state="normal",
                    command=lambda: __import__("webbrowser").open(maps_url)
                )
            lbl_coords.after(0, update)
        except Exception:
            lbl_coords.after(0, lambda: lbl_coords.config(
                text="No se pudo obtener ubicación"
            ))

    # ── Ventana de emergencia ─────────────────────────────────────
    def _show_emergency(self, auto=False):
        if self.emergency_win and tk.Toplevel.winfo_exists(self.emergency_win):
            self.emergency_win.lift()
            return

        win = tk.Toplevel(self.root)
        win.title("EMERGENCIA")
        win.configure(bg=DANG_C)
        win.geometry("480x460")
        win.resizable(False, False)
        win.grab_set()
        self.emergency_win = win

        tk.Label(win, text="🚨", font=("Helvetica", 48),
                 bg=DANG_C, fg="white").pack(pady=(20, 2))
        tk.Label(win, text="ALERTA DE EMERGENCIA",
                 font=("Helvetica", 20, "bold"),
                 bg=DANG_C, fg="white").pack()
        tk.Label(win,
                 text="Se ha detectado un nivel peligroso\nde monóxido de carbono (CO).",
                 font=("Helvetica", 11),
                 bg=DANG_C, fg="white", justify="center").pack(pady=(6, 0))

        loc_frame = tk.Frame(win, bg="#991B1B", padx=16, pady=10)
        loc_frame.pack(fill="x", padx=24, pady=(12, 0))
        tk.Label(loc_frame, text="📡  Tu ubicación aproximada",
                 font=("Helvetica", 9, "bold"),
                 bg="#991B1B", fg="#FCA5A5").pack(anchor="w")
        lbl_coords = tk.Label(loc_frame, text="Obteniendo coordenadas...",
                              font=("Courier", 11, "bold"),
                              bg="#991B1B", fg="white")
        lbl_coords.pack(anchor="w", pady=(2, 0))
        lbl_maps = tk.Label(loc_frame, text="",
                            font=("Helvetica", 9),
                            bg="#991B1B", fg="#FCA5A5")
        lbl_maps.pack(anchor="w")
        btn_maps = tk.Button(loc_frame,
                             text="Abrir en Google Maps →",
                             state="disabled",
                             bg="#7F1D1D", fg="white",
                             font=("Helvetica", 9, "bold"),
                             relief="flat", bd=0,
                             padx=10, pady=5, cursor="hand2")
        btn_maps.pack(anchor="w", pady=(6, 0))
        threading.Thread(
            target=self._fetch_location,
            args=(lbl_coords, lbl_maps, btn_maps),
            daemon=True
        ).start()

        inst_frame = tk.Frame(win, bg="#C41E1E", padx=20, pady=10)
        inst_frame.pack(fill="x", padx=24, pady=10)
        for line in [
            "1. Sal del lugar inmediatamente.",
            "2. No enciendas ningún aparato eléctrico.",
            "3. Llama al 112 (Europa) o 911 (América).",
            "4. No vuelvas hasta que los bomberos autoricen.",
        ]:
            tk.Label(inst_frame, text=line,
                     font=("Helvetica", 10, "bold"),
                     bg="#C41E1E", fg="white",
                     anchor="w").pack(fill="x", pady=1)

        tk.Label(win, text="☎ 112 / 911",
                 font=("Helvetica", 20, "bold"),
                 bg=DANG_C, fg="white").pack(pady=(4, 0))
        tk.Button(win, text="Entendido — Cerrar",
                  command=win.destroy,
                  bg="white", fg=DANG_C,
                  font=("Helvetica", 11, "bold"),
                  relief="flat", bd=0,
                  padx=16, pady=8, cursor="hand2"
                  ).pack(pady=(8, 16))

    # ── Logging ───────────────────────────────────────────────────
    def _toggle_logging(self):
        if not self.logging_active:
            filename = f"gas_guardian_{datetime.now():%Y%m%d_%H%M%S}.csv"
            self.csv_file = open(filename, "w", newline="")
            fieldnames = ["timestamp", "CO_RAW", "CO_PPM", "CO_AVG_PPM",
                          "STATUS", "TEMP_DHT", "HUM_DHT",
                          "MOTION", "ALARM", "LAT", "LON"]
            self.csv_writer = __import__("csv").DictWriter(
                self.csv_file, fieldnames=fieldnames, extrasaction="ignore"
            )
            self.csv_writer.writeheader()
            self.logging_active = True
            self.log_btn.config(text="⏹  Detener registro", bg=DANG_C)
        else:
            self.logging_active = False
            if self.csv_file:
                self.csv_file.close()
                self.csv_file   = None
                self.csv_writer = None
            self.log_btn.config(text="⏺  Iniciar registro", bg=ACCENT)

    def _export_csv(self):
        if not incidents:
            messagebox.showinfo("Exportar", "No hay incidentes registrados todavía.")
            return
        import csv as csv_mod
        filename = f"incidentes_{datetime.now():%Y%m%d_%H%M%S}.csv"
        with open(filename, "w", newline="") as f:
            writer = csv_mod.DictWriter(
                f, fieldnames=["timestamp", "ppm", "status", "lat", "lon"]
            )
            writer.writeheader()
            writer.writerows(incidents)
        messagebox.showinfo("Exportar", f"Incidentes guardados en:\n{filename}")

    def _quit(self):
        self.stop_event.set()
        if self.csv_file:
            self.csv_file.close()
        self.root.destroy()


# ─────────────────────────────────────────────────────────────────
# Pantalla de inicio
# ─────────────────────────────────────────────────────────────────
class LaunchScreen:
    """Ventana de selección antes de abrir el dashboard principal."""

    def __init__(self, root: tk.Tk):
        self.root   = root
        self.choice = None
        self.port   = "COM6"

        root.title("Gas Guardian — Inicio")
        root.configure(bg=BG)
        root.resizable(False, False)
        root.geometry("460x560")
        self._build()

    def _build(self):
        root = self.root

        tk.Label(root, text="💨", font=("Helvetica", 28), bg=BG).pack(pady=(12, 0))
        tk.Label(root, text="Gas Guardian",
                 font=("Helvetica", 18, "bold"),
                 bg=BG, fg=TEXT_DARK).pack()
        tk.Label(root, text="Monitor de calidad del aire",
                 font=("Helvetica", 11),
                 bg=BG, fg=TEXT_MID).pack(pady=(2, 10))
        tk.Frame(root, bg=CARD_BORDER, height=1).pack(fill="x", padx=32)

        demo_f = tk.Frame(root, bg=CARD, bd=0,
                          highlightthickness=1, highlightbackground=CARD_BORDER)
        demo_f.pack(fill="x", padx=32, pady=(20, 8))
        tk.Label(demo_f, text="🖥  Modo demo",
                 font=("Helvetica", 13, "bold"),
                 bg=CARD, fg=TEXT_DARK, anchor="w").pack(fill="x", padx=16, pady=(12, 2))
        tk.Label(demo_f, text="Datos simulados — sin Arduino necesario",
                 font=("Helvetica", 9),
                 bg=CARD, fg=TEXT_LIGHT, anchor="w").pack(fill="x", padx=16, pady=(0, 12))
        tk.Button(demo_f, text="Iniciar demo →",
                  command=self._launch_demo,
                  bg=ACCENT, fg="white",
                  font=("Helvetica", 10, "bold"),
                  relief="flat", bd=0,
                  padx=14, pady=7, cursor="hand2",
                  activebackground="#1D4ED8", activeforeground="white"
                  ).pack(anchor="e", padx=16, pady=(0, 12))

        ard_f = tk.Frame(root, bg=CARD, bd=0,
                         highlightthickness=1, highlightbackground=CARD_BORDER)
        ard_f.pack(fill="x", padx=32, pady=(0, 20))
        tk.Label(ard_f, text="🔌  Conectar Arduino",
                 font=("Helvetica", 13, "bold"),
                 bg=CARD, fg=TEXT_DARK, anchor="w").pack(fill="x", padx=16, pady=(12, 2))
        port_row = tk.Frame(ard_f, bg=CARD)
        port_row.pack(fill="x", padx=16, pady=(0, 8))
        tk.Label(port_row, text="Puerto:",
                 font=("Helvetica", 9),
                 bg=CARD, fg=TEXT_MID).pack(side="left")
        self.port_var = tk.StringVar(value="COM6")
        tk.Entry(port_row, textvariable=self.port_var,
                 font=("Helvetica", 10),
                 width=14, relief="flat", bd=0,
                 bg="#F3F4F6", fg=TEXT_DARK,
                 highlightthickness=1,
                 highlightbackground=CARD_BORDER
                 ).pack(side="left", padx=(6, 0), ipady=4, ipadx=4)
        tk.Label(ard_f, text="Ejemplos: COM3, COM6, /dev/ttyUSB0",
                 font=("Helvetica", 8),
                 bg=CARD, fg=TEXT_LIGHT, anchor="w").pack(fill="x", padx=16)
        tk.Button(ard_f, text="Conectar →",
                  command=self._launch_arduino,
                  bg=SAFE_C, fg="white",
                  font=("Helvetica", 10, "bold"),
                  relief="flat", bd=0,
                  padx=14, pady=7, cursor="hand2",
                  activebackground="#15803D", activeforeground="white"
                  ).pack(anchor="e", padx=16, pady=(6, 12))

    def _launch_demo(self):
        self.choice = "demo"
        self.root.destroy()

    def _launch_arduino(self):
        self.port   = self.port_var.get().strip() or "COM6"
        self.choice = "arduino"
        self.root.destroy()


# ─────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────
def main():
    splash = tk.Tk()
    launch = LaunchScreen(splash)
    splash.mainloop()

    if launch.choice is None:
        return

    root = tk.Tk()
    demo = (launch.choice == "demo")
    port = launch.port
    app  = GasGuardianApp(root, port, demo=demo)
    root.protocol("WM_DELETE_WINDOW", app._quit)
    root.mainloop()


if __name__ == "__main__":
    main()
