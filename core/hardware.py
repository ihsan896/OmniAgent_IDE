"""
OmniAgent_IDE - Çapraz Platform Donanım Tanıma & Lokal Model Önerici (core/hardware.py)
Sürüm: 1.0
Tanım:
- RAM (psutil), CPU çekirdekleri + AVX2/NEON desteği ve GPU/VRAM (NVIDIA nvidia-smi,
  AMD rocm-smi/sysfs, Intel Iris Xe/Arc paylaşımlı bellek, Apple Silicon unified memory,
  Windows WMI/PowerShell) tespiti yapar.
- Yerel modelleri MoE toplam parametre ağırlığı (aktif değil toplam ağırlık!) + hedef
  num_ctx için KV-Cache RAM maliyeti + çalışma zamanı payıyla hesaplar ve 4 seviyede puanlar:
  'Optimal (GPU)' | 'Uyumlu (Hibrit/CPU)' | 'Sınırda' | 'Yetersiz'.
"""

import json
import math
import platform
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List

try:
    import psutil
except ImportError:
    psutil = None

QUANT_BYTES_PER_PARAM: Dict[str, float] = {
    "Q2_K": 0.35,
    "Q3_K_M": 0.48,
    "Q4_K_M": 0.60,
    "Q4_0": 0.58,
    "Q5_K_M": 0.72,
    "Q6_K": 0.85,
    "Q8_0": 1.08,
    "FP16": 2.05,
    "BF16": 2.05,
}


@dataclass
class GPUInfo:
    name: str
    vendor: str
    vram_gb: float
    unified_memory: bool = False


@dataclass
class HardwareProfile:
    os_name: str
    arch: str
    ram_total_gb: float
    ram_available_gb: float
    cpu_name: str
    cpu_physical_cores: int
    cpu_logical_cores: int
    has_avx2: bool
    has_neon: bool
    gpus: List[GPUInfo] = field(default_factory=list)
    dedicated_vram_gb: float = 0.0
    effective_gpu_mem_gb: float = 0.0
    is_unified_memory: bool = False

    def gpu_summary(self, lang: str = "EN") -> str:
        if not self.gpus:
            return "Dahili / CPU" if str(lang or "EN").upper() == "TR" else "Integrated / CPU"
        parts = []
        for g in self.gpus:
            tag = "Unified" if g.unified_memory else "VRAM"
            parts.append(f"{g.name} ({g.vram_gb:.1f} GB {tag})")
        return " + ".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["gpu_summary"] = self.gpu_summary()
        return d


def _run_probe(argv: List[str], timeout: int = 3) -> str:
    try:
        res = subprocess.run(
            argv,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="ignore",
        )
        return res.stdout.strip() if res.returncode == 0 else ""
    except Exception:
        return ""


def _detect_cpu_features() -> tuple[str, bool, bool]:
    sys_name = platform.system()
    arch = platform.machine().lower()
    cpu_name = platform.processor() or arch
    has_avx2 = False
    has_neon = arch in ("aarch64", "arm64")

    if sys_name == "Linux":
        cpuinfo = Path("/proc/cpuinfo")
        if cpuinfo.exists():
            txt = cpuinfo.read_text(encoding="utf-8", errors="ignore")
            m_name = re.search(r"model name\s*:\s*(.+)", txt)
            if m_name:
                cpu_name = m_name.group(1).strip()
            flags_m = re.search(r"(?:flags|Features)\s*:\s*(.+)", txt)
            if flags_m:
                flags = set(flags_m.group(1).lower().split())
                has_avx2 = "avx2" in flags
                has_neon = has_neon or ("asimd" in flags or "neon" in flags)
    elif sys_name == "Darwin":
        brand = _run_probe(["sysctl", "-n", "machdep.cpu.brand_string"])
        if brand:
            cpu_name = brand
        feats = _run_probe(["sysctl", "-n", "machdep.cpu.leaf7_features"]).lower()
        has_avx2 = "avx2" in feats
    elif sys_name == "Windows":
        out = _run_probe(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"])
        if out:
            cpu_name = out.splitlines()[0].strip()
        # Modern x86_64 Windows CPUs (post-2013) overwhelmingly support AVX2
        if arch in ("amd64", "x86_64"):
            has_avx2 = True

    return cpu_name, has_avx2, has_neon


def _parse_windows_gpu_probe(raw_json: str, ram_total_gb: float) -> List[GPUInfo]:
    """
    Parses Windows GPU probe JSON preferring 64-bit registry `qwMemorySize`
    (`HardwareInformation.qwMemorySize`) over 32-bit WMI `AdapterRAM` (capped at 4 GB).
    """
    parsed_gpus: List[GPUInfo] = []
    if not raw_json:
        return parsed_gpus
    try:
        data = json.loads(raw_json)
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("Name") or item.get("DriverDesc") or "GPU").strip()
            qw_raw = item.get("qwMemorySize")
            if qw_raw is None:
                qw_raw = item.get("HardwareInformation.qwMemorySize")
            vram_bytes = 0.0
            if qw_raw is not None:
                try:
                    if isinstance(qw_raw, (int, float)):
                        vram_bytes = float(qw_raw)
                    elif isinstance(qw_raw, str) and qw_raw.strip().isdigit():
                        vram_bytes = float(int(qw_raw.strip()))
                except (TypeError, ValueError):
                    vram_bytes = 0.0
            if vram_bytes <= 0:
                try:
                    vram_bytes = float(item.get("AdapterRAM") or 0)
                except (TypeError, ValueError):
                    vram_bytes = 0.0
            adapter_gb = vram_bytes / (1024 ** 3)
            low = name.lower()
            is_intel = "intel" in low
            vendor = (
                "NVIDIA" if "nvidia" in low
                else ("AMD" if "amd" in low or "radeon" in low else ("Intel" if is_intel else "GPU"))
            )
            vram_gb = (
                round(min(ram_total_gb * 0.5, max(adapter_gb, 2.0)), 2)
                if is_intel
                else round(max(adapter_gb, 1.0), 2)
            )
            parsed_gpus.append(GPUInfo(name=name, vendor=vendor, vram_gb=vram_gb, unified_memory=is_intel))
    except Exception:
        return []
    return parsed_gpus

def _detect_gpus(ram_total_gb: float, ram_available_gb: float) -> List[GPUInfo]:
    gpus: List[GPUInfo] = []
    sys_name = platform.system()
    arch = platform.machine().lower()

    # 1. NVIDIA (Linux + Windows)
    if shutil.which("nvidia-smi"):
        out = _run_probe([
            "nvidia-smi",
            "--query-gpu=name,memory.total",
            "--format=csv,noheader,nounits",
        ])
        for line in out.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2:
                try:
                    vram_gb = round(float(parts[1]) / 1024.0, 2)
                    gpus.append(GPUInfo(name=parts[0], vendor="NVIDIA", vram_gb=vram_gb, unified_memory=False))
                except ValueError:
                    continue

    # 2. Apple Silicon Unified Memory
    if sys_name == "Darwin" and arch in ("arm64", "aarch64"):
        usable = round(ram_total_gb * 0.75, 2)
        gpus.append(GPUInfo(name="Apple Silicon GPU", vendor="Apple", vram_gb=usable, unified_memory=True))
        return gpus

    # 3. Linux AMD ROCm / sysfs & Intel Iris Xe / Arc
    if sys_name == "Linux" and not gpus:
        # AMD sysfs VRAM check
        drm_root = Path("/sys/class/drm")
        if drm_root.exists():
            for vram_file in drm_root.glob("card*/device/mem_info_vram_total"):
                try:
                    vram_bytes = int(vram_file.read_text().strip())
                    if vram_bytes > 512 * 1024 * 1024:
                        gpus.append(GPUInfo(
                            name="AMD Radeon GPU",
                            vendor="AMD",
                            vram_gb=round(vram_bytes / (1024 ** 3), 2),
                            unified_memory=False,
                        ))
                except Exception:
                    continue

        # Intel Iris Xe / Arc integrated/shared memory via lspci
        if not gpus and shutil.which("lspci"):
            lspci_out = _run_probe(["lspci"])
            for line in lspci_out.splitlines():
                if any(k in line for k in ("VGA compatible controller", "3D controller", "Display controller")):
                    desc = line.split(":", 2)[-1].strip()
                    if "intel" in desc.lower():
                        shared_gb = round(min(ram_total_gb * 0.5, max(ram_available_gb * 0.65, 2.0)), 2)
                        gpus.append(GPUInfo(name=desc, vendor="Intel", vram_gb=shared_gb, unified_memory=True))
                    elif "amd" in desc.lower() or "ati" in desc.lower():
                        shared_gb = round(min(ram_total_gb * 0.5, 8.0), 2)
                        gpus.append(GPUInfo(name=desc, vendor="AMD", vram_gb=shared_gb, unified_memory=True))


    # 4. Windows registry 64-bit qwMemorySize + WMI AdapterRAM fallback (if no NVIDIA detected)
    if sys_name == "Windows" and not gpus:
        ps = _run_probe([
            "powershell", "-NoProfile", "-Command",
            r"$reg = Get-ItemProperty 'HKLM:\SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*' -ErrorAction SilentlyContinue | "
            "Where-Object { $_.DriverDesc -and $_.'HardwareInformation.qwMemorySize' } | "
            "Select-Object @{Name='Name';Expression={$_.DriverDesc}}, @{Name='qwMemorySize';Expression={$_.'HardwareInformation.qwMemorySize'}}; "
            "if ($reg) { $reg | ConvertTo-Json } else { Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM | ConvertTo-Json }",
        ], timeout=4)
        gpus.extend(_parse_windows_gpu_probe(ps, ram_total_gb))

    return gpus


def detect_hardware() -> HardwareProfile:
    """Mevcut makinenin RAM, CPU ve GPU/VRAM donanım profilini tespit eder."""
    if psutil is not None:
        vm = psutil.virtual_memory()
        ram_total_gb = round(vm.total / (1024 ** 3), 2)
        ram_available_gb = round(vm.available / (1024 ** 3), 2)
        phys_cores = psutil.cpu_count(logical=False) or 2
        log_cores = psutil.cpu_count(logical=True) or phys_cores
    else:
        ram_total_gb = 8.0
        ram_available_gb = 4.0
        phys_cores = 2
        log_cores = 4

    cpu_name, has_avx2, has_neon = _detect_cpu_features()
    gpus = _detect_gpus(ram_total_gb, ram_available_gb)

    dedicated_vram = round(sum(g.vram_gb for g in gpus if not g.unified_memory), 2)
    unified_vram = round(max((g.vram_gb for g in gpus if g.unified_memory), default=0.0), 2)
    is_unified = dedicated_vram == 0.0 and unified_vram > 0.0
    effective_gpu = dedicated_vram if dedicated_vram > 0 else unified_vram

    return HardwareProfile(
        os_name=platform.system(),
        arch=platform.machine(),
        ram_total_gb=ram_total_gb,
        ram_available_gb=ram_available_gb,
        cpu_name=cpu_name,
        cpu_physical_cores=phys_cores,
        cpu_logical_cores=log_cores,
        has_avx2=has_avx2,
        has_neon=has_neon,
        gpus=gpus,
        dedicated_vram_gb=dedicated_vram,
        effective_gpu_mem_gb=effective_gpu,
        is_unified_memory=is_unified,
    )


def estimate_model_memory(model_entry: Dict[str, Any], target_ctx: int = 8192) -> Dict[str, Any]:
    """
    Bir yerel modelin toplam RAM/VRAM gereksinimini hesaplar:
    - MoE modellerde aktif parametre değil TOPLAM parametre ağırlığı (params_total_b) kullanılır.
    - Hedef num_ctx için KV-Cache maliyeti ve çalışma zamanı (GGML/OS) payı eklenir.
    """
    params_total_b = float(model_entry.get("params_total_b") or 4.0)
    params_active_b = float(model_entry.get("params_active_b") or params_total_b)
    is_moe = bool(model_entry.get("is_moe", False))
    quant = str(model_entry.get("quant", "Q4_K_M") or "Q4_K_M").upper()
    bpp = QUANT_BYTES_PER_PARAM.get(quant, 0.60)

    # Ağırlık hesabı: bilinen disk_gb varsa alt sınır olarak MoE toplam ağırlığıyla doğrula
    theoretical_weights = round(params_total_b * bpp, 2)
    disk_gb = float(model_entry.get("disk_gb") or 0.0)
    weights_gb = round(max(disk_gb, theoretical_weights * 0.85) if disk_gb > 0 else theoretical_weights, 2)

    # KV-Cache hesabı (GQA mimarisi varsayımıyla context ve toplam boyut ölçekli)
    ctx_k = max(1.0, float(target_ctx) / 1024.0)
    kv_per_1k = 0.035 + 0.012 * math.sqrt(max(params_total_b, 1.0))
    kv_cache_gb = round(ctx_k * kv_per_1k, 2)

    overhead_gb = 0.60
    total_required_gb = round(weights_gb + kv_cache_gb + overhead_gb, 2)

    return {
        "params_total_b": params_total_b,
        "params_active_b": params_active_b,
        "is_moe": is_moe,
        "quant": quant,
        "target_ctx": int(target_ctx),
        "weights_gb": weights_gb,
        "kv_cache_gb": kv_cache_gb,
        "overhead_gb": overhead_gb,
        "total_required_gb": total_required_gb,
    }


def score_local_model(
    profile: HardwareProfile,
    model_entry: Dict[str, Any],
    target_ctx: int = 8192,
    lang: str = "EN",
) -> Dict[str, Any]:
    """Donanım profili + MoE/KV-Cache hesabına göre modeli 4 kademede puanlar."""
    mem = estimate_model_memory(model_entry, target_ctx=target_ctx)
    req_gb = mem["total_required_gb"]

    # Apple Silicon unified memory gerçek yüksek bant genişlikli GPU belleği gibi davranır
    has_apple_gpu = any(g.vendor == "Apple" for g in profile.gpus)
    fast_gpu_gb = profile.effective_gpu_mem_gb if has_apple_gpu else profile.dedicated_vram_gb

    # Sistemin güvenli kullanılabilir RAM bütçesi (OS için en az 2.0-2.5 GB ayrılır)
    comfortable_ram = max(0.0, profile.ram_total_gb - 2.5)
    max_ram = max(0.0, profile.ram_total_gb - 1.5)

    is_en = str(lang or "EN").upper() != "TR"

    if fast_gpu_gb >= req_gb * 1.10:
        tier = "optimal_gpu"
        label = "Optimal (GPU)"
        score = min(100, int(92 + min(8, (fast_gpu_gb - req_gb) * 1.5)))
    elif comfortable_ram >= req_gb * 1.05:
        tier = "compatible_hybrid"
        label = "Compatible (Hybrid/CPU)" if is_en else "Uyumlu (Hibrit/CPU)"
        bonus = 8 if (profile.dedicated_vram_gb > 0 or profile.has_avx2 or profile.has_neon) else 0
        ratio = req_gb / max(comfortable_ram, 0.1)
        score = max(62, min(89, int(82 - ratio * 18 + bonus)))
    elif max_ram >= req_gb:
        tier = "borderline"
        label = "Borderline" if is_en else "Sınırda"
        score = 45
    else:
        tier = "insufficient"
        label = "Insufficient" if is_en else "Yetersiz"
        score = max(5, int(30 * (max_ram / max(req_gb, 0.1))))

    moe_note = ""
    if mem["is_moe"]:
        moe_note = (
            f"MoE ({mem['params_total_b']}B total / {mem['params_active_b']}B active)"
            if is_en
            else f"MoE ({mem['params_total_b']}B toplam ağırlık / {mem['params_active_b']}B aktif)"
        )

    return {
        **model_entry,
        "memory": mem,
        "tier": tier,
        "tier_label": label,
        "score": score,
        "moe_note": moe_note,
    }


def recommend_local_models(
    profile: HardwareProfile,
    local_models: List[Dict[str, Any]],
    target_ctx: int = 8192,
    lang: str = "EN",
    uncensored_only: bool = False,
    compatible_only: bool = False,
) -> List[Dict[str, Any]]:
    """Yerel modelleri donanım uyum puanına göre sıralayıp döndürür."""
    scored: List[Dict[str, Any]] = []
    for m in local_models:
        if not m.get("is_local", True):
            continue
        if uncensored_only and not m.get("uncensored", False):
            continue
        item = score_local_model(profile, m, target_ctx=target_ctx, lang=lang)
        if compatible_only and item["tier"] == "insufficient":
            continue
        scored.append(item)

    scored.sort(key=lambda x: (x["score"], x.get("uncensored", False), x["memory"]["params_total_b"]), reverse=True)
    return scored
