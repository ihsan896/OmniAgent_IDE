"""i18n parity, ASCII branding & fixed execution mode contract tests."""

import re

from core.agent import EXECUTION_MODES
from core.i18n import TRANSLATIONS


def test_en_tr_key_parity():
    en_keys = set(TRANSLATIONS["EN"])
    tr_keys = set(TRANSLATIONS["TR"])
    assert en_keys == tr_keys, f"EN-TR={en_keys - tr_keys} TR-EN={tr_keys - en_keys}"


def test_en_tr_placeholder_parity():
    for key in TRANSLATIONS["EN"]:
        en_ph = set(re.findall(r"\{(\w+)\}", TRANSLATIONS["EN"][key]))
        tr_ph = set(re.findall(r"\{(\w+)\}", TRANSLATIONS["TR"][key]))
        assert en_ph == tr_ph, f"Placeholder mismatch for {key}: EN={en_ph} TR={tr_ph}"


def test_execution_modes_are_fixed_english():
    assert EXECUTION_MODES == ("Turbo", "Full Ask", "Read-Only")


def test_no_dotted_capital_i_in_brand_strings():
    for lang, table in TRANSLATIONS.items():
        for key, value in table.items():
            assert "OmniAgent_İDE" not in value, f"Dotted I in {lang}.{key}: {value!r}"
            assert "OMNIAGENT_İDE" not in value, f"Dotted I in {lang}.{key}: {value!r}"
