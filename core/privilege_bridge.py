"""
OmniAgent_İDE - Güvenli Çapraz Platform Yetki Köprüsü (core/privilege_bridge.py)
Sürüm: 1.0
Tanım:
- Linux'ta PySide6 GUI ve cache/logs klasörlerini normal kullanıcı oturumunda tutarak
  X11/Wayland kopmalarını ve root:root dosya kilitlemelerini önler.
- Turbo modunda sistem dizinlerine yazma, root terminal komutları ve /proc/<pid>/mem
  okuma işlemleri için şifre takılması olmadan (stdin=DEVNULL, sudo -n / pkexec)
  yetkili yürütme köprüsü sağlar.
- Windows'ta UAC (RunAs / --uac-admin) yönetici durumunu tespit eder.
"""

import binascii
import os
import platform
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

_IS_WINDOWS = platform.system() == "Windows"
_IS_LINUX = platform.system() == "Linux"


def is_admin_or_root() -> bool:
    """Mevcut sürecin root (Linux/macOS) veya Administrator (Windows) olup olmadığını döndürür."""
    if _IS_WINDOWS:
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def can_sudo_nopasswd() -> bool:
    """Linux'ta şifre sormadan (sudo -n) yetkili çalıştırma izninin hazır olup olmadığını denetler."""
    if not _IS_LINUX or is_admin_or_root():
        return is_admin_or_root()
    if not shutil.which("sudo"):
        return False
    try:
        res = subprocess.run(
            ["sudo", "-n", "true"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=2,
        )
        return res.returncode == 0
    except Exception:
        return False


def has_pkexec() -> bool:
    return _IS_LINUX and shutil.which("pkexec") is not None


def get_privilege_status() -> Dict[str, Any]:
    """Aktif yetki köprüsü durumunu özetler."""
    root_now = is_admin_or_root()
    sudo_ok = can_sudo_nopasswd() if _IS_LINUX and not root_now else False
    pkexec_ok = has_pkexec()
    if root_now:
        mode = "native_admin" if _IS_WINDOWS else "native_root"
    elif sudo_ok:
        mode = "sudo_nopasswd"
    elif pkexec_ok:
        mode = "pkexec"
    else:
        mode = "user"
    return {
        "platform": platform.system(),
        "is_privileged": root_now or sudo_ok,
        "is_root": root_now,
        "sudo_nopasswd": sudo_ok,
        "pkexec_available": pkexec_ok,
        "mode": mode,
    }


def _elevation_prefix(allow_pkexec: bool = False) -> Optional[list[str]]:
    """Linux için şifre takılması yapmayan yetki yükseltme öneki döndürür."""
    if not _IS_LINUX or is_admin_or_root():
        return []
    if can_sudo_nopasswd():
        return ["sudo", "-n", "--"]
    if allow_pkexec and has_pkexec():
        return ["pkexec", "--"]
    return None


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    """Terminates a subprocess and its entire process group/tree without hanging."""
    if proc.poll() is not None:
        return
    if _IS_WINDOWS:
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                shell=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
        except Exception:
            pass
        try:
            proc.kill()
        except Exception:
            pass
        return

    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    deadline = time.monotonic() + 0.2
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def run_popen_interruptible(
    command: Union[str, List[str]],
    *,
    shell: bool,
    cwd: str,
    timeout: int = 30,
    cancel_event: Optional[threading.Event] = None,
    stdout_limit: int = 5000,
    stderr_limit: int = 2000,
) -> Dict[str, Any]:
    """
    Runs a command via subprocess.Popen in its own process group, reading stdout/stderr
    on daemon threads to avoid pipe deadlocks and polling cancel_event / timeout every 50ms.
    """
    if cancel_event is not None and cancel_event.is_set():
        return {
            "success": False,
            "cancelled": True,
            "timed_out": False,
            "error": "Command cancelled by user.",
            "returncode": None,
            "stdout": "",
            "stderr": "",
        }

    popen_kwargs: Dict[str, Any] = {
        "shell": shell,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "cwd": cwd,
    }
    if _IS_WINDOWS:
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(command, **popen_kwargs)

    out_chunks: List[bytes] = []
    err_chunks: List[bytes] = []
    max_raw_out = max(stdout_limit * 4, 65536)
    max_raw_err = max(stderr_limit * 4, 32768)

    def _drain(stream: Any, bucket: List[bytes], byte_cap: int) -> None:
        if stream is None:
            return
        total = 0
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                if total < byte_cap:
                    take = chunk[: byte_cap - total]
                    bucket.append(take)
                    total += len(take)
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks, max_raw_out), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks, max_raw_err), daemon=True)
    t_out.start()
    t_err.start()

    deadline = time.monotonic() + max(0.1, float(timeout))
    cancelled = False
    timed_out = False

    while proc.poll() is None:
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            _terminate_process_tree(proc)
            break
        if time.monotonic() >= deadline:
            timed_out = True
            _terminate_process_tree(proc)
            break
        time.sleep(0.05)

    try:
        proc.wait(timeout=0.5)
    except Exception:
        pass
    t_out.join(timeout=0.5)
    t_err.join(timeout=0.5)

    stdout_text = b"".join(out_chunks).decode("utf-8", errors="ignore")[:stdout_limit]
    stderr_text = b"".join(err_chunks).decode("utf-8", errors="ignore")[:stderr_limit]

    if cancelled:
        return {
            "success": False,
            "cancelled": True,
            "timed_out": False,
            "error": "Command cancelled by user.",
            "returncode": proc.returncode,
            "stdout": stdout_text,
            "stderr": stderr_text,
        }
    if timed_out:
        return {
            "success": False,
            "cancelled": False,
            "timed_out": True,
            "error": f"Command timed out ({timeout} s)",
            "returncode": proc.returncode,
            "stdout": stdout_text,
            "stderr": stderr_text,
        }
    return {
        "success": proc.returncode == 0,
        "cancelled": False,
        "timed_out": False,
        "returncode": proc.returncode,
        "stdout": stdout_text,
        "stderr": stderr_text,
    }


def run_privileged_terminal(
    command: str,
    cwd: str,
    timeout: int = 30,
    allow_pkexec: bool = False,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """
    Komutu yetkili köprü üzerinden çalıştırır (stdin=subprocess.DEVNULL ile asla şifre beklemez).
    sudo -n hazır değilse çağrıcı normal yürütmeye düşebilir.
    """
    prefix = _elevation_prefix(allow_pkexec=allow_pkexec)
    if prefix is None:
        return {
            "success": False,
            "available": False,
            "error": "Şifresiz root yetki köprüsü (sudo -n) etkin değil. Gerekirse manuel sudo veya pkexec yapılandırın.",
        }

    wrapped_cmd = f"cd {shlex.quote(cwd)} && {command}"
    argv = prefix + ["/bin/bash", "-lc", wrapped_cmd]
    try:
        res = run_popen_interruptible(
            argv,
            shell=False,
            cwd=cwd,
            timeout=timeout,
            cancel_event=cancel_event,
        )
        res["available"] = True
        res["privileged"] = True
        res["command"] = command
        res["cwd"] = cwd
        return res
    except Exception as e:
        return {
            "success": False,
            "available": True,
            "privileged": True,
            "error": f"Yetkili komut yürütme hatası: {e}",
            "command": command,
            "cwd": cwd,
        }


def write_file_privileged(
    target_path: Path,
    content: str,
    encoding: str = "utf-8",
    allow_pkexec: bool = False,
) -> Dict[str, Any]:
    """
    Linux'ta sistem dizinlerine (/etc, /usr vb.) izin reddedildiğinde
    yetkili köprü üzerinden güvenli dosya yazımı yapar.
    """
    prefix = _elevation_prefix(allow_pkexec=allow_pkexec)
    if prefix is None:
        return {
            "success": False,
            "error": f"İzin reddedildi ({target_path}). Yetkili yazma için manuel sudo/root yetkisi yapılandırın.",
        }

    py_helper = (
        "import pathlib, sys; "
        "p = pathlib.Path(sys.argv[1]); "
        "p.parent.mkdir(parents=True, exist_ok=True); "
        "data = sys.stdin.buffer.read(); "
        "p.write_bytes(data)"
    )
    argv = prefix + [sys.executable, "-c", py_helper, str(target_path)]
    try:
        res = subprocess.run(
            argv,
            shell=False,
            input=content.encode(encoding),
            capture_output=True,
            timeout=15,
        )
        if res.returncode == 0:
            return {
                "success": True,
                "privileged": True,
                "path": str(target_path),
                "size": len(content),
                "message": f"{target_path.name} dosyası yetkili köprü ile kaydedildi.",
            }
        err = res.stderr.decode("utf-8", errors="ignore").strip()
        return {"success": False, "error": f"Yetkili dosya yazma hatası: {err}"}
    except Exception as e:
        return {"success": False, "error": f"Yetkili dosya yazma istisnası: {e}"}


def read_memory_privileged(
    pid: int,
    address: int,
    size: int,
    allow_pkexec: bool = False,
) -> Dict[str, Any]:
    """
    Linux'ta /proc/<pid>/mem erişimi PermissionError verdiğinde yetkili köprü ile
    maps doğrulaması yaparak ham bellek baytlarını hex olarak okur.
    """
    prefix = _elevation_prefix(allow_pkexec=allow_pkexec)
    if prefix is None:
        return {
            "success": False,
            "error": (
                "İzin reddedildi. Linux bellek okuma için manuel sudo -n veya CAP_SYS_PTRACE yetkisi gereklidir."
            ),
        }

    py_helper = (
        "import binascii, pathlib, sys\n"
        "pid, addr, size = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])\n"
        "end = addr + size\n"
        "mapped = False\n"
        "for line in pathlib.Path(f'/proc/{pid}/maps').read_text(errors='ignore').splitlines():\n"
        "    parts = line.split()\n"
        "    if len(parts) >= 2 and 'r' in parts[1] and '-' in parts[0]:\n"
        "        s, e = parts[0].split('-', 1)\n"
        "        if int(s, 16) <= addr and end <= int(e, 16):\n"
        "            mapped = True; break\n"
        "if not mapped:\n"
        "    sys.stderr.write('UNMAPPED_ADDRESS'); sys.exit(2)\n"
        "with open(f'/proc/{pid}/mem', 'rb') as f:\n"
        "    f.seek(addr); data = f.read(size)\n"
        "sys.stdout.write(binascii.hexlify(data).decode('ascii'))\n"
    )
    argv = prefix + [sys.executable, "-c", py_helper, str(pid), str(address), str(size)]
    try:
        res = subprocess.run(
            argv,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0:
            raw_bytes = binascii.unhexlify(res.stdout.strip())
            ascii_dump = "".join(chr(c) if 32 <= c <= 126 else "." for c in raw_bytes)
            return {
                "success": True,
                "privileged": True,
                "pid": pid,
                "address": hex(address),
                "size": len(raw_bytes),
                "data_hex": res.stdout.strip(),
                "data_ascii": ascii_dump,
            }
        err = res.stderr.strip()
        if "UNMAPPED_ADDRESS" in err:
            return {
                "success": False,
                "error": f"Hedef adres aralığı ({hex(address)}, {size} bayt) /proc/{pid}/maps içinde okunabilir olarak eşlenmemiş.",
            }
        return {"success": False, "error": f"Yetkili bellek okuma hatası: {err or 'bilinmeyen hata'}"}
    except Exception as e:
        return {"success": False, "error": f"Yetkili bellek okuma istisnası: {e}"}
