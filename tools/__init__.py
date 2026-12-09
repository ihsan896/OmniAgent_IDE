"""
OmniAgent_İDE - Core Tools (Araç Takımı)
Sürüm: 2.2 (Workspace Isolated & Multi-Mode Edition)
Tanım: Ajanın yerel dosya sistemine, terminale, internete, işlem belleğine ve kalıcı hafızaya erişimini sağlayan araçlar.
Tüm önbellek yolları dinamik PROJECT_ROOT tabanlı, dosya/terminal işlemleri aktif WORKSPACE_DIR tabanlıdır.
"""

import os
import sys
import json
import subprocess
import re
import platform
import binascii
import threading
from pathlib import Path
from typing import Optional, Dict, Any, List, Union

from core.paths import CACHE_DIR, CHATS_DIR, PROJECT_ROOT, ensure_runtime_dirs
from core.privilege_bridge import (
    can_sudo_nopasswd,
    read_memory_privileged,
    run_privileged_terminal,
    write_file_privileged,
)

# Aktif Host PC Çalışma Dizini (Workspace) — dosya araçları ve execute_terminal burayı hedefler
_WORKSPACE_LOCK = threading.RLock()
_WORKSPACE_DIR: Path = PROJECT_ROOT

# RapidOCR tekil (lazy singleton) önbelleği
_OCR_LOCK = threading.Lock()
_OCR_ENGINE = None

# Gerekli dizinleri garantiye al (cache/ ve logs/ her zaman PROJECT_ROOT içinde kalır)
ensure_runtime_dirs()


def get_workspace_dir() -> Path:
    """Aktif hedef çalışma dizinini (Workspace) mutlak Path olarak döndürür."""
    with _WORKSPACE_LOCK:
        return _WORKSPACE_DIR


def set_workspace_dir(directory: Optional[Union[str, Path]]) -> Path:
    """
    Host PC üzerindeki aktif proje çalışma dizinini günceller.
    None verilirse varsayılan PROJECT_ROOT'a sıfırlar.
    CACHE_DIR ve CHATS_DIR sabit olarak OmniAgent_İDE PROJECT_ROOT kökünde kalır.
    """
    global _WORKSPACE_DIR
    with _WORKSPACE_LOCK:
        if directory is None or str(directory).strip() == "":
            _WORKSPACE_DIR = PROJECT_ROOT
            return _WORKSPACE_DIR
        target = Path(directory).expanduser().resolve()
        if not target.exists() or not target.is_dir():
            raise ValueError(f"Geçersiz çalışma dizini: {directory}")
        _WORKSPACE_DIR = target
        return _WORKSPACE_DIR


# ============================================================================
# 1. DOSYA SİSTEMİ ARAÇLARI (Gelişmiş & SSD Korumalı)
# ============================================================================

def _resolve_path(file_path: str) -> Path:
    """Verilen yolu mutlak yola çevirir; göreceli yolları aktif WORKSPACE_DIR ile bağlar."""
    p = Path(file_path).expanduser()
    if p.is_absolute():
        return p
    return get_workspace_dir() / p


def read_file(file_path: str, encoding: str = "utf-8") -> Dict[str, Any]:
    """
    Belirtilen dosyanın içeriğini okur.
    SSD ve RAM koruması: 100 KB üzerindeki dosyalar kırpılarak okunur.
    """
    try:
        path = _resolve_path(file_path)
        if not path.exists():
            return {"success": False, "error": f"Dosya bulunamadı: {file_path}", "resolved_path": str(path)}

        if not path.is_file():
            return {"success": False, "error": f"Belirtilen yol bir dosya değil: {file_path}"}

        MAX_SIZE = 100 * 1024  # 100 KB güvenlik sınırı
        file_size = path.stat().st_size

        if file_size > MAX_SIZE:
            with open(path, 'r', encoding=encoding, errors="ignore") as f:
                head = f.read(MAX_SIZE // 2)

            return {
                "success": True,
                "path": str(path.resolve()),
                "content": f"{head}\n\n... [DOSYA ÇOK BÜYÜK ({file_size / 1024:.1f} KB), SADECE İLK 50 KB OKUNDU - RAM/SSD KORUMASI DEVREDE] ...",
                "size": file_size,
                "lines": -1,
                "warning": "Dosya boyutu çok büyük olduğu için kırpıldı."
            }

        content = path.read_text(encoding=encoding, errors="ignore")
        return {
            "success": True,
            "path": str(path.resolve()),
            "content": content,
            "size": len(content),
            "lines": content.count('\n') + 1
        }
    except Exception as e:
        return {"success": False, "error": f"Dosya okuma hatası: {str(e)}"}


def write_file(file_path: str, content: str, encoding: str = "utf-8", privileged: bool = False) -> Dict[str, Any]:
    """
    Belirtilen dosyaya metin yazar. Dosya yoksa veya üst klasörleri eksikse otomatik oluşturur.
    Sistem dizinlerinde PermissionError alınırsa ve privileged=True ise root köprüsüyle yazar.
    """
    path = _resolve_path(file_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding=encoding)
        return {
            "success": True,
            "path": str(path.resolve()),
            "size": len(content),
            "message": f"{path.name} dosyası başarıyla kaydedildi."
        }
    except PermissionError:
        if privileged and platform.system() == "Linux":
            return write_file_privileged(path, content, encoding=encoding)
        return {"success": False, "error": f"Dosya yazma izni reddedildi: {path}"}
    except Exception as e:
        return {"success": False, "error": f"Dosya yazma hatası: {str(e)}"}


def patch_file(file_path: str, old_text: str, new_text: str, privileged: bool = False) -> Dict[str, Any]:
    """
    Belirtilen dosya içerisindeki bir metin bloğunu yenisiyle değiştirir (Diff tabanlı akıllı yama).
    """
    try:
        path = _resolve_path(file_path)
        if not path.exists():
            return {"success": False, "error": f"Dosya bulunamadı: {file_path}"}

        content = path.read_text(encoding="utf-8", errors="ignore")

        if old_text not in content:
            return {"success": False, "error": "Değiştirilmek istenen eski metin dosyada bulunamadı."}

        new_content = content.replace(old_text, new_text, 1)
        try:
            path.write_text(new_content, encoding="utf-8")
        except PermissionError:
            if privileged and platform.system() == "Linux":
                priv_res = write_file_privileged(path, new_content, encoding="utf-8")
                if priv_res.get("success"):
                    priv_res["changes"] = 1
                return priv_res
            return {"success": False, "error": f"Yama yazma izni reddedildi: {path}"}

        return {
            "success": True,
            "path": str(path.resolve()),
            "changes": 1,
            "message": f"{path.name} dosyası başarıyla güncellendi."
        }
    except Exception as e:
        return {"success": False, "error": f"Yama uygulama hatası: {str(e)}"}


def list_dir(directory: str = ".", recursive: bool = False) -> Dict[str, Any]:
    """
    Klasör içeriğini listeler.
    Büyük kütüphane klasörlerini (.git, node_modules, venv vb.) atlayarak bellek şişmesini engeller.
    Maksimum 500 dosya listelenir.
    """
    try:
        path = _resolve_path(directory)
        if not path.exists():
            return {"success": False, "error": f"Dizin bulunamadı: {directory}"}

        if not path.is_dir():
            return {"success": False, "error": f"Belirtilen yol bir dizin değil: {directory}"}

        ignore_dirs = {'.git', 'node_modules', 'venv', '__pycache__', '.idea', '.vscode', 'build', 'dist', '.pytest_cache'}

        files = []
        if recursive:
            for root, dirs, filenames in os.walk(path):
                dirs[:] = [d for d in dirs if d not in ignore_dirs]
                for name in filenames:
                    rel_path = os.path.relpath(os.path.join(root, name), path)
                    files.append(rel_path)
                    if len(files) >= 500:
                        break
                if len(files) >= 500:
                    break
        else:
            for f in path.iterdir():
                if f.name not in ignore_dirs:
                    entry = f.name + ("/" if f.is_dir() else "")
                    files.append(entry)

        return {
            "success": True,
            "directory": str(path.resolve()),
            "items": files[:500],
            "count": len(files),
            "warning": "500'den fazla öğe bulundu, liste sınırlandırıldı." if len(files) >= 500 else None
        }
    except Exception as e:
        return {"success": False, "error": f"Dizin listeleme hatası: {str(e)}"}


# ============================================================================
# 2. TERMİNAL YÜRÜTÜCÜ (GOD MODE)
# ============================================================================

def execute_terminal(command: str, timeout: int = 30, shell: bool = True, privileged: bool = False) -> Dict[str, Any]:
    """
    Sistemde doğrudan terminal komutu (Bash / CMD / PowerShell) çalıştırır.
    Komut aktif Host PC çalışma dizininde (WORKSPACE_DIR) ve stdin=subprocess.DEVNULL ile
    (etkileşimli şifre/girdi takılması olmadan) yürütülür.
    Linux'ta Turbo modunda sudo -n köprüsü hazırsa tam root yetkisiyle çalışır.
    """
    active_cwd = str(get_workspace_dir())

    if privileged and platform.system() == "Linux" and can_sudo_nopasswd():
        priv_res = run_privileged_terminal(command, cwd=active_cwd, timeout=timeout)
        if priv_res.get("available"):
            return priv_res

    try:
        result = subprocess.run(
            command,
            shell=shell,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="ignore",
            cwd=active_cwd
        )

        return {
            "success": result.returncode == 0,
            "command": command,
            "cwd": active_cwd,
            "returncode": result.returncode,
            "stdout": result.stdout[:5000],  # Maksimum 5000 karakter bellek koruması
            "stderr": result.stderr[:2000]
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "error": f"Komut zaman aşımına uğradı ({timeout} sn)", "command": command, "cwd": active_cwd}
    except Exception as e:
        return {"success": False, "error": f"Komut yürütme hatası: {str(e)}", "command": command, "cwd": active_cwd}


# ============================================================================
# 3. İNTERNET VE WEB ARAÇLARI
# ============================================================================



def browser_search(query: str, max_results: int = 5) -> dict:
    """
    DuckDuckGo üzerinden arama yapar.
    """
    try:
        from duckduckgo_search import DDGS
        
        results = []
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results):
                results.append({
                    "title": r.get("title", ""),
                    "body": r.get("body", ""),
                    "href": r.get("href", "")
                })
        
        return {
            "success": True,
            "results": results,
            "count": len(results)
        }
    except Exception as e:
        return {"success": False, "error": str(e)}

def browser_fetch(url: str, timeout: int = 30) -> dict:
    """
    Verilen URL'deki sayfanın içeriğini çeker, temizler ve metin olarak döndürür.
    """
    try:
        import requests
        from bs4 import BeautifulSoup
        
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        response = requests.get(url, timeout=timeout, headers=headers)
        response.raise_for_status()
        
        soup = BeautifulSoup(response.text, "html.parser")
        
        # Başlığı al
        title = soup.title.string.strip() if soup.title else "Başlık yok"
        
        # Script ve stil etiketlerini kaldır
        for script in soup(["script", "style", "nav", "header", "footer", "aside"]):
            script.decompose()
        
        # Metni temizle
        text = soup.get_text(separator="\n", strip=True)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        page_content = "\n".join(lines)
        
        return {
            "success": True,
            "content": page_content[:10000],  # 10K karakter ile sınırla
            "title": title,
            "url": url
        }
    except requests.exceptions.Timeout:
        return {"success": False, "error": f"Zaman aşımı ({timeout}s)"}
    except requests.exceptions.HTTPError as e:
        return {"success": False, "error": f"HTTP Hatası: {e.response.status_code}"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "İnternet bağlantısı yok"}
    except ImportError:
        return {"success": False, "error": "requests veya beautifulsoup4 kütüphanesi kurulu değil."}
    except Exception as e:
        return {"success": False, "error": str(e)}

def browser_analyze(url: str, query: str) -> dict:
    """Verilen URL'deki sayfa içeriğini indirir ve belirli bir sorguya (örneğin güvenlik, XSS vb.) göre analiz yapmak üzere içeriği döndürür."""
    fetch_result = browser_fetch(url)
    if not fetch_result.get("success"):
        return fetch_result
    
    return {
        "success": True,
        "url": url,
        "analysis_query": query,
        "content_snippet": fetch_result["content"]
    }

# ============================================================================
# 4. OCR (GÖRSEL METİN AYIKLAMA)
# ============================================================================




def _get_ocr_engine():
    """Caches RapidOCR engine as a module-level lazy singleton (rapidocr_onnxruntime -> rapidocr fallback)."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        with _OCR_LOCK:
            if _OCR_ENGINE is None:
                try:
                    from rapidocr_onnxruntime import RapidOCR
                except ImportError:
                    from rapidocr import RapidOCR
                _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def ocr_image(image_path: str) -> Dict[str, Any]:
    """Extracts text from image files using the cached RapidOCR singleton (supports both rapidocr_onnxruntime and rapidocr)."""
    try:
        path = _resolve_path(image_path)
        if not path.exists():
            return {"success": False, "error": f"Image file not found: {image_path}"}

        ocr = _get_ocr_engine()
        raw = ocr(str(path.resolve()))
        lines: List[str] = []

        if hasattr(raw, "txts") and raw.txts:
            lines = [str(item) for item in raw.txts if item]
        elif isinstance(raw, tuple) and len(raw) >= 1 and raw[0]:
            for item in raw[0]:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    lines.append(str(item[1]))
                elif item:
                    lines.append(str(item))
        elif isinstance(raw, list):
            for item in raw:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    lines.append(str(item[1]))
                elif item:
                    lines.append(str(item))

        if lines:
            text = "\n".join(lines)
            return {
                "success": True,
                "path": str(path.resolve()),
                "text": text,
                "lines": len(lines)
            }
        else:
            return {"success": False, "error": "No readable text detected in the image."}
    except ImportError:
        return {
            "success": False,
            "error": "Optional OCR library not installed (install 'rapidocr-onnxruntime' or 'rapidocr onnxruntime')."
        }
    except Exception as e:
        return {"success": False, "error": f"OCR processing error: {str(e)}"}


# ============================================================================
# 5. TERSİNE MÜHENDİSLİK VE BELLEK ANALİZİ (REVERSE ENGINEERING & PROCESS)
# ============================================================================

def list_processes(name_filter: str = "") -> Dict[str, Any]:
    """Çalışan sistem süreçlerini (PID, İsim, RAM Kullanımı) listeler."""
    try:
        import psutil
        processes = []
        for proc in psutil.process_iter(['pid', 'name', 'memory_info']):
            try:
                p_name = proc.info.get('name') or ""
                if not name_filter or name_filter.lower() in p_name.lower():
                    mem_rss = proc.info.get('memory_info').rss if proc.info.get('memory_info') else 0
                    processes.append({
                        "pid": proc.info['pid'],
                        "name": p_name,
                        "memory_mb": round(mem_rss / (1024 * 1024), 2)
                    })
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        # En çok RAM kullanan ilk 100 işlemi sırala
        processes.sort(key=lambda x: x['memory_mb'], reverse=True)
        return {
            "success": True,
            "count": len(processes),
            "processes": processes[:100]
        }
    except ImportError:
        return {"success": False, "error": "psutil kütüphanesi kurulu değil."}
    except Exception as e:
        return {"success": False, "error": f"Süreç listesi alınamadı: {str(e)}"}


def _is_linux_address_mapped(pid: int, address: int, size: int) -> Optional[bool]:
    """Linux /proc/<pid>/maps üzerinden [address, address+size) aralığının okunabilir olduğunu doğrular."""
    maps_path = Path(f"/proc/{pid}/maps")
    try:
        end_addr = address + size
        with open(maps_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 2:
                    continue
                addr_range, perms = parts[0], parts[1]
                if "r" not in perms or "-" not in addr_range:
                    continue
                start_s, stop_s = addr_range.split("-", 1)
                start_i = int(start_s, 16)
                stop_i = int(stop_s, 16)
                if start_i <= address and end_addr <= stop_i:
                    return True
        return False
    except PermissionError:
        return None
    except OSError:
        return None


def read_memory(pid: int, address_hex: str, size: int = 64, privileged: bool = False) -> Dict[str, Any]:
    """
    Belirtilen PID numaralı sürecin hedef bellek adresinden (hex) ham bayt okur (Cheat Engine tarzı bellek dökümü).
    """
    try:
        pid = int(pid)
        size = int(size)
        if pid <= 0:
            return {"success": False, "error": f"Geçersiz PID değeri: {pid}"}
        if size <= 0 or size > 65536:
            return {"success": False, "error": "Okuma boyutu (size) 1 ile 65536 bayt arasında olmalıdır."}

        address = int(str(address_hex).strip(), 16)
        if address < 0:
            return {"success": False, "error": f"Negatif bellek adresi geçersiz: {address_hex}"}

        data = b""
        sys_platform = platform.system()

        if sys_platform == "Windows":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.ReadProcessMemory.argtypes = [
                wintypes.HANDLE,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_size_t),
            ]
            kernel32.ReadProcessMemory.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            PROCESS_VM_READ = 0x0010
            PROCESS_QUERY_INFORMATION = 0x0400

            process_handle = kernel32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
            if not process_handle:
                return {"success": False, "error": f"OpenProcess başarısız (Yönetici izni gereklidir). PID: {pid}"}

            try:
                buffer = ctypes.create_string_buffer(size)
                bytes_read = ctypes.c_size_t(0)
                if kernel32.ReadProcessMemory(
                    process_handle, ctypes.c_void_p(address), buffer, size, ctypes.byref(bytes_read)
                ):
                    data = buffer.raw[:bytes_read.value]
                else:
                    return {"success": False, "error": "ReadProcessMemory başarısız. Bellek adresi geçersiz veya sayfa korumalı."}
            finally:
                kernel32.CloseHandle(process_handle)

        elif sys_platform == "Linux":
            mapped = _is_linux_address_mapped(pid, address, size)
            if mapped is False:
                return {
                    "success": False,
                    "error": f"Hedef adres aralığı ({address_hex}, {size} bayt) /proc/{pid}/maps içinde okunabilir olarak eşlenmemiş."
                }
            try:
                with open(f"/proc/{pid}/mem", "rb") as mem_file:
                    mem_file.seek(address)
                    data = mem_file.read(size)
            except PermissionError:
                if privileged:
                    return read_memory_privileged(pid, address, size)
                return {"success": False, "error": "İzin reddedildi. Linux bellek okuma için CAP_SYS_PTRACE veya yetkili root köprüsü gereklidir."}
            except OSError as e:
                return {"success": False, "error": f"/proc/{pid}/mem okuma hatası: {str(e)}"}
        else:
            return {"success": False, "error": f"Desteklenmeyen işletim sistemi: {sys_platform}"}

        hex_dump = binascii.hexlify(data).decode('utf-8')
        ascii_dump = ''.join(chr(c) if 32 <= c <= 126 else '.' for c in data)

        return {
            "success": True,
            "pid": pid,
            "address": address_hex,
            "size": len(data),
            "data_hex": hex_dump,
            "data_ascii": ascii_dump
        }
    except ValueError:
        return {"success": False, "error": f"Geçersiz onaltılık (hex) adres veya sayı biçimi: {address_hex}"}
    except Exception as e:
        return {"success": False, "error": f"Bellek okuma sırasında beklenmeyen hata: {str(e)}"}


# ============================================================================
# 6. SEMANTİK HAFIZA VE ÖĞRENME (MEMORIZE)
# ============================================================================


def _sanitize_chat_id(chat_id: str) -> str:
    """chat_id değerini path traversal saldırılarına karşı yalnızca [a-zA-Z0-9_-] ile sınırlar."""
    cleaned = re.sub(r'[^a-zA-Z0-9_-]', '', str(chat_id or '').strip())
    return cleaned[:64] if cleaned else "default"


def memorize(chat_id: str = "", fact: str = "", category: str = "genel") -> dict:
    """
    Bilgiyi kalıcı hafızaya kaydeder.
    
    Args:
        chat_id: Sohbet ID'si
        fact: Kaydedilecek bilgi
        category: Kategori (web_arastirma, rev_eng, kod_analizi, genel)
    """
    try:
        from datetime import datetime
        import json
        
        # Eğer parametreler kaymışsa düzelt
        if chat_id and not fact and (" " in chat_id or len(chat_id) > 40):
            fact = chat_id
            chat_id = "default"
            
        safe_chat_id = _sanitize_chat_id(chat_id)

        if not fact:
            return {"success": False, "error": "Kaydedilecek bilgi ('fact') boş olamaz."}
            
        cache_root = CACHE_DIR.resolve()
        memory_file = (cache_root / f"memory_{safe_chat_id}.json").resolve()
        if memory_file.parent != cache_root:
            return {"success": False, "error": "Geçersiz sohbet kimliği (yol ihlali engellendi)."}
        
        if memory_file.exists():
            try:
                with open(memory_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if not isinstance(data, list):
                        data = []
            except:
                data = []
        else:
            data = []
        
        data.append({
            "fact": fact,
            "category": category,
            "timestamp": datetime.now().isoformat(),
            "chat_id": safe_chat_id
        })
        
        with open(memory_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        
        return {"success": True, "message": "Hafızaya kaydedildi.", "fact": fact, "chat_id": safe_chat_id}
    except Exception as e:
        return {"success": False, "error": str(e)}

def archive(content: str, category: str, tags: list = None) -> dict:
    """
    Global arşive kaydeder.
    """
    try:
        from datetime import datetime
        import json
        
        archive_file = CACHE_DIR / "global_archive.json"
        
        if archive_file.exists():
            try:
                with open(archive_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if not isinstance(data, list):
                        data = []
            except:
                data = []
        else:
            data = []
        
        entry = {
            "content": content,
            "category": category,
            "tags": tags or [],
            "timestamp": datetime.now().isoformat()
        }
        data.append(entry)
        
        with open(archive_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        
        return {"success": True, "message": "Arşive kaydedildi."}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================================
# 7. ARAÇ SÖZLÜĞÜ VE KAYIT HARİTASI
# ============================================================================

TOOLS = {
    "read_file": read_file,
    "write_file": write_file,
    "patch_file": patch_file,
    "list_dir": list_dir,
    "execute_terminal": execute_terminal,
    "browser_search": browser_search,
    "browser_fetch": browser_fetch,
    "browser_analyze": browser_analyze,
    "ocr_image": ocr_image,
    "list_processes": list_processes,
    "read_memory": read_memory,
    "memorize": memorize,
    "archive": archive
}