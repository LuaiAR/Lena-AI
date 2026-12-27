"""Read-only Windows application discovery. Never run a shortcut's arguments."""
import os
from pathlib import Path
import re
import shutil


def _registered(exe):
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + exe
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as entry:
                    raw = winreg.QueryValueEx(entry, "")[0]
                yield Path(os.path.expandvars(raw.strip('"')))
            except OSError:
                continue


def _shortcuts(name):
    import pythoncom
    from win32com.client import Dispatch
    pythoncom.CoInitialize()
    shell = None
    try:
        shell = Dispatch("WScript.Shell")
        for key in ("Desktop", "AllUsersDesktop", "Programs", "AllUsersPrograms"):
            folder = shell.SpecialFolders(key)
            if not folder:
                continue
            root = Path(folder)
            for link in root.glob("*.lnk" if "Desktop" in key else "**/*.lnk"):
                # Ignore helpers, uninstallers and similarly named products.
                match = re.fullmatch(re.escape(name) + r"(?:\s+v?(\d+(?:\.\d+)*))?", link.stem, re.I)
                if not match:
                    continue
                try:
                    path = Path(shell.CreateShortcut(str(link)).TargetPath)
                except pythoncom.com_error:
                    continue
                if path.name.casefold() == "blender-launcher.exe" and name.casefold() == "blender":
                    cli = path.with_name("blender.exe")
                    if cli.is_file():
                        path = cli
                if path.suffix.lower() == ".exe" and path.is_file():
                    yield tuple(map(int, (match[1] or "0").split("."))), path
    finally:
        del shell
        pythoncom.CoUninitialize()


def locate(target):
    name = target.strip().strip('"')
    if not name or any(c in name for c in '/\\:*?"<>|\r\n'):
        return None
    name = re.sub(r"\.exe$", "", name, flags=re.I)
    exe = name + ".exe"
    if os.name != "nt":
        return shutil.which(name)
    for path in _registered(exe):
        if path.is_absolute() and path.is_file():
            return str(path)
    found = shutil.which(exe)
    if found:
        return str(Path(found).resolve())
    matches = list(_shortcuts(name))
    if not matches:
        return None
    latest = max(version for version, _ in matches)
    choices = {p for version, p in matches if version == latest}
    if len(choices) != 1:
        raise ValueError("Multiple installations found. Ask which executable to use.")
    return str(choices.pop())
