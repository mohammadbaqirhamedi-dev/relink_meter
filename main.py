import os
import re
import time
import sqlite3
import asyncio
import threading
import requests
from datetime import datetime
import flet as ft

ROUTER_BASE = "http://192.168.8.1"
LOGIN_URL = f"{ROUTER_BASE}/script/dispatch?act=login"
HOME_DATA_URL = f"{ROUTER_BASE}/script/DoGetHomeData.cgi"
DEV_URL = f"{ROUTER_BASE}/script/DoGetDev.cgi?nop=0"
HASHED_PASS = "852215924354c7e703e5a4f52a6f05c4"
INTERVAL_SEC = 3

START_HOUR = 7
END_HOUR = 24

def parse_speed_to_mb(speed_str, seconds):
    if not speed_str:
        return 0.0
    clean = str(speed_str).replace("\\", "").strip().upper()
    match = re.search(r"([\d\.]+)\s*(B|KB|MB|GB)/S", clean)
    if not match:
        return 0.0
    val = float(match.group(1))
    unit = match.group(2)
    units = {"B": 1 / (1024 * 1024), "KB": 1 / 1024, "MB": 1.0, "GB": 1024.0}
    return val * units.get(unit, 0.0) * seconds

def fmt_size(mb):
    return f"{round(mb, 2)} MB" if mb < 1024 else f"{round(mb / 1024, 2)} GB"

def main(page: ft.Page):
    page.title = "Re-Link Monitor"
    page.bgcolor = "#0B1120"
    page.theme_mode = ft.ThemeMode.DARK
    page.padding = ft.Padding.only(left=16, right=16, top=36, bottom=16)
    page.scroll = ft.ScrollMode.AUTO

    state = {
        "status_text": "Connecting to 192.168.8.1...",
        "status_color": "#38BDF8",
        "online_macs": set(),
        "running": True
    }
    storage_dir = os.getenv("FLET_APP_STORAGE_DATA") or os.path.dirname(os.path.abspath(__file__))
    db_path = os.path.join(storage_dir, "relink_usage.db")
    pause_flag = os.path.join(storage_dir, "paused.flag")
    conn = sqlite3.connect(db_path, timeout=10)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS usage_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mac TEXT, device_name TEXT, ip TEXT, band TEXT,
            dl_mb REAL, ul_mb REAL, date_str TEXT, month_str TEXT
        )
    """)
    conn.commit()
    conn.close()

    lbl_status = ft.Text(state["status_text"], size=13, color=state["status_color"])
    val_devices = ft.Text("0", size=18, weight=ft.FontWeight.BOLD, color="#38BDF8")
    val_today = ft.Text("0 MB", size=18, weight=ft.FontWeight.BOLD, color="#4ADE80")
    val_month = ft.Text("0 MB", size=18, weight=ft.FontWeight.BOLD, color="#C084FC")
    devices_column = ft.Column(spacing=10)

    def make_stat_box(label, val_control):
        return ft.Container(
            content=ft.Column([
                ft.Text(label, size=12, color="#94A3B8"),
                val_control
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=4),
            bgcolor="#1E293B",
            border_radius=14,
            padding=12,
            expand=True
        )

    def toggle_pause(e):
        if os.path.exists(pause_flag):
            os.remove(pause_flag)
            btn_pause.text = "PAUSE"
            btn_pause.bgcolor = "#F59E0B"
        else:
            with open(pause_flag, "w") as f:
                f.write("1")
            btn_pause.text = "RESUME"
            btn_pause.bgcolor = "#22C55E"
        page.update()

    is_init_paused = os.path.exists(pause_flag)
    btn_pause = ft.Button(
        content="RESUME" if is_init_paused else "PAUSE",
        bgcolor="#22C55E" if is_init_paused else "#F59E0B",
        color="#0B1120",
        on_click=toggle_pause,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10))
    )

    header_row = ft.Row([
        ft.Text("Re-Link Monitor", size=22, weight=ft.FontWeight.BOLD, color="#F8FAFC"),
        btn_pause
    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN)

    stats_row = ft.Row([
        make_stat_box("Devices", val_devices),
        make_stat_box("Today Total", val_today),
        make_stat_box("Month Total", val_month)
    ], spacing=10)

    page.add(
        header_row,
        lbl_status,
        ft.Divider(height=6, color="transparent"),
        stats_row,
        ft.Divider(height=10, color="transparent"),
        ft.Text("Connected & Saved Devices:", size=15, weight=ft.FontWeight.BOLD, color="#E2E8F0"),
        devices_column
    )

    def refresh_ui():
        lbl_status.value = state["status_text"]
        lbl_status.color = state["status_color"]
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        month = now.strftime("%Y-%m")

        try:
            conn = sqlite3.connect(db_path, timeout=5)
            c = conn.cursor()

            c.execute("SELECT SUM(dl_mb + ul_mb) FROM usage_log WHERE date_str=?", (today,))
            t_mb = c.fetchone()[0] or 0.0
            val_today.value = fmt_size(t_mb)

            c.execute("SELECT SUM(dl_mb + ul_mb) FROM usage_log WHERE month_str=?", (month,))
            m_mb = c.fetchone()[0] or 0.0
            val_month.value = fmt_size(m_mb)

            c.execute("""
                SELECT mac, MAX(device_name), MAX(ip), MAX(band),
                       SUM(CASE WHEN date_str=? THEN dl_mb + ul_mb ELSE 0 END),
                       SUM(dl_mb + ul_mb)
                FROM usage_log WHERE month_str=? GROUP BY mac ORDER BY 6 DESC
            """, (today, month))

            rows = c.fetchall()
            val_devices.value = str(len(rows))
            devices_column.controls.clear()

            for mac, name, ip, band, d_mb, m_mb in rows:
                clean_name = "".join(ch for ch in str(name) if 32 <= ord(ch) < 127).strip() or f"Phone ({ip})"
                is_on = mac in state["online_macs"]
                card = ft.Container(
                    bgcolor="#1E293B",
                    border_radius=16,
                    padding=14,
                    content=ft.Column([
                        ft.Row([
                            ft.Text(clean_name, size=16, weight=ft.FontWeight.BOLD, color="#38BDF8", expand=True),
                            ft.Text(
                                "● ONLINE" if is_on else "○ OFFLINE",
                                size=11,
                                weight=ft.FontWeight.BOLD,
                                color="#4ADE80" if is_on else "#64748B"
                            )
                        ]),
                        ft.Text(f"IP: {ip or '-'}  •  Band: {band or '-'}  •  MAC: {mac}", size=11, color="#94A3B8"),
                        ft.Row([
                            ft.Text(f"Today: {fmt_size(d_mb)}", size=13, weight=ft.FontWeight.BOLD, color="#4ADE80"),
                            ft.Text(f"Month: {fmt_size(m_mb)}", size=13, weight=ft.FontWeight.BOLD, color="#C084FC")
                        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN)
                    ], spacing=6)
                )
                devices_column.controls.append(card)

            conn.close()
            page.update()
        except Exception:
            pass

    async def worker():
        session = requests.Session()

        def do_login():
            try:
                session.post(LOGIN_URL, data={"abcdef": HASHED_PASS}, timeout=4)
                return True
            except Exception:
                return False

        do_login()

        while state["running"]:
            t0 = time.time()
            now = datetime.now()

            if os.path.exists(pause_flag):
                state["status_text"] = "PAUSED Manually (Previous data saved)"
                state["status_color"] = "#FBBF24"
                refresh_ui()
                await asyncio.sleep(INTERVAL_SEC)
                continue

            if now.hour < START_HOUR or now.hour >= END_HOUR:
                state["status_text"] = "Night Sleep (12:00 AM - 07:00 AM) | Auto-starts at 7 AM"
                state["status_color"] = "#94A3B8"
                refresh_ui()
                await asyncio.sleep(5)
                continue

            try:
                session.get(f"{HOME_DATA_URL}?addd={int(time.time()*1000)}", timeout=3)
                res = session.get(f"{DEV_URL}&_={int(time.time()*1000)}", timeout=4)

                if res.status_code != 200 or "login" in res.text.lower():
                    if do_login():
                        session.get(f"{HOME_DATA_URL}?addd={int(time.time()*1000)}", timeout=3)
                        res = session.get(f"{DEV_URL}&_={int(time.time()*1000)}", timeout=4)

                data = res.json()
                dev_list = data if isinstance(data, list) else data.get("data", data.get("devlist", []))
                if isinstance(dev_list, dict):
                    dev_list = list(dev_list.values())

                today = now.strftime("%Y-%m-%d")
                month = now.strftime("%Y-%m")
                online_set = set()

                conn = sqlite3.connect(db_path, timeout=10)
                c = conn.cursor()

                for dev in dev_list:
                    if not isinstance(dev, dict) or str(dev.get("active", "1")) != "1":
                        continue
                    mac = str(dev.get("mac", "")).strip() or f"IP_{dev.get('ipaddr', 'unknown')}"
                    online_set.add(mac)
                    name = dev.get("hostname") or dev.get("name") or f"Phone ({dev.get('ipaddr', '')})"
                    ip = dev.get("ipaddr", "-")
                    band = dev.get("band", "-")
                    dl_mb = parse_speed_to_mb(dev.get("downloadspeed", "0B/s"), INTERVAL_SEC)
                    ul_mb = parse_speed_to_mb(dev.get("uploadspeed", "0B/s"), INTERVAL_SEC)

                    c.execute("""
                        INSERT INTO usage_log (mac, device_name, ip, band, dl_mb, ul_mb, date_str, month_str)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (mac, name, ip, band, dl_mb, ul_mb, today, month))

                conn.commit()
                conn.close()

                state["online_macs"] = online_set
                state["status_text"] = f"Connected • {len(online_set)} Online • {now.strftime('%H:%M:%S')}"
                state["status_color"] = "#4ADE80"

            except Exception as e:
                state["status_text"] = f"Router Error: {str(e)[:42]}"
                state["status_color"] = "#F87171"

            refresh_ui()
            await asyncio.sleep(max(0.5, INTERVAL_SEC - (time.time() - t0)))
    page.run_task(worker)

ft.run(main)
