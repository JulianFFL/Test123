"""Baut installer/KI-Slicer-Installer.bat (eine Datei: Batch-Huelle + PowerShell-Skript)."""
from pathlib import Path

root = Path(__file__).resolve().parent.parent
ps = (root / "installer" / "KI-Slicer-Installer.ps1").read_text(encoding="utf-8")
head = (
    "@echo off\r\n"
    "chcp 65001 >nul\r\n"
    "title KI-Slicer Installer\r\n"
    "powershell -NoProfile -ExecutionPolicy Bypass -Command \"$f=[Environment]::GetEnvironmentVariable('KIS_SELF'); "
    "$s=[IO.File]::ReadAllText($f,[Text.Encoding]::UTF8); $i=$s.LastIndexOf('#==POWERSHELL==#'); "
    "iex $s.Substring($i)\"\r\n"
    "exit /b %errorlevel%\r\n"
)
# Pfad der eigenen Datei ueber eine Umgebungsvariable uebergeben (robust bei Leerzeichen/Apostrophen)
head = head.replace("title KI-Slicer Installer\r\n", "title KI-Slicer Installer\r\nset \"KIS_SELF=%~f0\"\r\n")
out = head + "#==POWERSHELL==#\r\n" + ps.replace("\r\n", "\n").replace("\n", "\r\n")
(root / "installer" / "KI-Slicer-Installer.bat").write_bytes(out.encode("utf-8"))
print("ok", len(out))
