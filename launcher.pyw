"""Startet den KI-Slicer ohne Konsolenfenster (Desktop-Verknuepfung zeigt hierher).

1. Laeuft er schon? -> nur den Browser oeffnen.
2. Update von GitHub pruefen und einspielen.
3. Server starten und Browser oeffnen.
"""
import os
import socket
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)
sys.path.insert(0, str(HERE))
# Installation: <inst>/app (Code) und <inst>/data (Nutzerdaten)
os.environ.setdefault("KISLICER_DATA", str(HERE.parent / "data") if (HERE.parent / "venv").exists() else str(HERE / "data"))
DATA = Path(os.environ["KISLICER_DATA"])
DATA.mkdir(parents=True, exist_ok=True)
LOG = DATA / "ki-slicer.log"

# pythonw hat keine Konsole: Ausgaben in eine Logdatei
if sys.stdout is None or "pythonw" in sys.executable.lower():
    f = open(LOG, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f
print(f"\n===== Start {time.strftime('%Y-%m-%d %H:%M:%S')} =====")


def port_open(port):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    from kislicer import config as C
    cfg = C.load()
    port = cfg.get("port", 8765)
    url = f"http://localhost:{port}"
    if "--after-update" in sys.argv:
        for _ in range(50):           # warten, bis die alte Instanz beendet ist
            if not port_open(port):
                break
            time.sleep(0.2)
    elif port_open(port):
        # Laeuft schon: ggf. Update ueber die laufende Instanz einspielen, dann Browser oeffnen
        try:
            import json
            import urllib.request
            chk = json.loads(urllib.request.urlopen(url + "/api/update/check", timeout=10).read())
            if chk.get("available"):
                urllib.request.urlopen(urllib.request.Request(url + "/api/update/apply", method="POST"), timeout=180).read()
                for _ in range(100):          # Neustart abwarten
                    time.sleep(0.3)
                    try:
                        urllib.request.urlopen(url + "/api/version", timeout=2)
                        break
                    except Exception:
                        pass
        except Exception as e:
            print("Update ueber laufende Instanz fehlgeschlagen:", e)
        webbrowser.open(url)
        return
    if "--no-update" not in sys.argv:
        try:
            from kislicer import updater
            if updater.apply():
                # neu starten, damit der neue Code geladen wird
                import subprocess
                subprocess.Popen([sys.executable, str(HERE / "launcher.pyw"), "--no-update"], cwd=str(HERE))
                return
        except Exception as e:
            print("Update-Pruefung fehlgeschlagen:", e)
    import uvicorn
    import app as A

    def open_browser():
        for _ in range(100):
            if port_open(port):
                webbrowser.open(url)
                return
            time.sleep(0.1)
    threading.Thread(target=open_browser, daemon=True).start()
    uvicorn.run(A.app, host="127.0.0.1", port=port, log_level="warning")


try:
    main()
except Exception:
    traceback.print_exc()
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, f"Der KI-Slicer konnte nicht starten.\nDetails: {LOG}", "KI-Slicer", 0x10)
    except Exception:
        pass
