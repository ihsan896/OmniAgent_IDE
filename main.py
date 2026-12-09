import sys
import os
import argparse
import time
from pathlib import Path

# PySide6 modüllerini içeri aktar
try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    print("HATA: PySide6 kurulu değil! Lütfen 'pip install PySide6' komutunu çalıştırın.")
    sys.exit(1)

# Proje dizinini sistem yoluna ekle (PyInstaller frozen uyumlu)
if not getattr(sys, "frozen", False):
    _SRC_ROOT = Path(__file__).resolve().parent
    if str(_SRC_ROOT) not in sys.path:
        sys.path.insert(0, str(_SRC_ROOT))

from core.catalog import CatalogManager
from core.factory_reset import factory_reset, reset_onboarding
from core.model_registry import ModelRegistry
from core.paths import CACHE_DIR, PROJECT_ROOT, ensure_runtime_dirs
from core.settings import SettingsManager
from ui.main_window import MainWindow
from ui.oobe_wizard import OOBEWizard
from ui.theme_manager import apply_settings_to_app
from tools import TOOLS

def run_stress_test():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    print("=== OMNIAGENT_İDE STRESS TEST BASLIYOR ===")
    
    # Gerekli klasörleri oluştur (frozen modda .exe yanında sabit)
    ensure_runtime_dirs()
    cache_dir = CACHE_DIR
    test_results_file = cache_dir / "test_results.txt"
    
    results = []
    
    # Senaryo 1: Dosya Okuma/Yazma Testi
    start_time = time.time()
    for i in range(10):
        TOOLS["write_file"](str(cache_dir / f"test_{i}.txt"), f"Test verisi {i}")
    write_time = time.time() - start_time
    results.append(f"10 Dosya Yazma Süresi: {write_time:.2f} saniye")
    
    # Senaryo 2: Terminal Komutları Testi
    start_time = time.time()
    for i in range(5):
        TOOLS["execute_terminal"]("echo test", timeout=2, shell=True)
    term_time = time.time() - start_time
    results.append(f"5 Terminal Komutu Süresi: {term_time:.2f} saniye")
    
    # Sonuçları Kaydet
    try:
        import psutil
        ram_usage = psutil.virtual_memory().percent
        results.append(f"Test Sonu RAM Kullanımı: %{ram_usage}")
    except ImportError:
        results.append("psutil kurulu olmadığı için RAM okunamadı.")
        
    with open(test_results_file, "w", encoding="utf-8") as f:
        f.write("\n".join(results))
        
    print("\n".join(results))
    print(f"\nTest tamamlandi. Sonuclar kaydedildi: {test_results_file}")
    sys.exit(0)

def parse_cli_args(argv=None):
    parser = argparse.ArgumentParser(description="OmniAgent_İDE Başlatıcı")
    parser.add_argument(
        "target_dir",
        nargs="?",
        default=None,
        help="Açılışta bağlanacak hedef Host PC proje dizini (opsiyonel)",
    )
    parser.add_argument(
        "--workspace",
        "-w",
        dest="workspace",
        default=None,
        help="Açılışta bağlanacak hedef Host PC çalışma dizini",
    )
    parser.add_argument("--test", action="store_true", help="Stres test modunu çalıştırır (Arayüzsüz)")
    parser.add_argument(
        "--reset-onboarding",
        action="store_true",
        help="Yumuşak sıfırlama: OOBE kurulum ekranını yeniden açar (API anahtarlarını ve sohbetleri korur)",
    )
    parser.add_argument(
        "--factory-reset",
        action="store_true",
        help="Tam fabrika sıfırlaması: ayarları ve önbelleği sıfırlar (keys.json.bak yedeği alarak)",
    )
    parser.add_argument(
        "--no-backup-keys",
        action="store_true",
        help="--factory-reset ile kullanıldığında cache/keys.json yedeği alınmaz",
    )
    return parser.parse_args(argv)


def resolve_initial_workspace(args) -> str | None:
    candidate = args.workspace or args.target_dir
    if not candidate:
        return None
    p = Path(candidate).expanduser().resolve()
    if p.exists() and p.is_dir():
        return str(p)
    print(f"[UYARI] Belirtilen çalışma dizini bulunamadı veya klasör değil: {candidate}")
    return None


def main():
    args = parse_cli_args()
    
    if args.test:
        run_stress_test()
        return

    ensure_runtime_dirs()

    # İsteğe bağlı temiz başlangıç / fabrika sıfırlaması (OOBE'yi temiz test etmek için)
    if args.factory_reset:
        res = factory_reset(backup_keys=not args.no_backup_keys)
        print(f"[Factory Reset] Tamamlandı. Yedek anahtar: {res.get('backed_up_keys_path') or 'yok'}")
    elif args.reset_onboarding:
        reset_onboarding()
        print("[Reset Onboarding] İlk açılış kurulum ekranı sıfırlandı (API anahtarları korundu).")

    initial_workspace = resolve_initial_workspace(args)
        
    # Uygulama örneğini oluştur
    app = QApplication(sys.argv)
    
    # Koyu/açık tema stilleriyle uyumlu Fusion motorunu kullan
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)

    # Kalıcı kişiselleştirme ayarlarını yükle (cache/settings.json — varsayılan dil: EN)
    settings_mgr = SettingsManager()
    apply_settings_to_app(app, settings_mgr.get_all())

    # İlk açılışta Windows 11 tarzı tam ekran 3 adımlı OOBE sihirbazını göster (--test modunda açılmaz)
    if not settings_mgr.is_onboarding_completed():
        wizard = OOBEWizard(
            settings_mgr,
            model_registry=ModelRegistry(),
            catalog_manager=CatalogManager(),
            fullscreen=True,
        )
        wizard.exec()
        apply_settings_to_app(app, settings_mgr.get_all())
    
    # Ana pencereyi başlat
    window = MainWindow(initial_workspace=initial_workspace, settings_manager=settings_mgr)
    window.show()
    
    # Uygulama döngüsünü başlat
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
