"""
OmniAgent_İDE - Geriye Dönük Uyumlu İlk Açılış Sihirbazı Sarmalayıcısı (ui/onboarding_dialog.py)
Faz 7 itibarıyla tam ekran 3 adımlı OOBEWizard sınıfını (ui/oobe_wizard.py) dışa aktarır.
"""

from ui.oobe_wizard import OOBEWizard as OnboardingDialog, compute_auto_tuned_hardware

__all__ = ["OnboardingDialog", "compute_auto_tuned_hardware"]
