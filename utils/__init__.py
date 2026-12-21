"""
OmniAgent_İDE - Yardımcı Araçlar ve Doğrulayıcılar (Utils)
Sürüm: 2.1
Amaç: LLM model çıktılarının JSON şemasını doğrulamak, hata kodlarını yönetmek ve sistem yardımcıları sunmak.
"""

import ast
import re
import json
from typing import Dict, Any, Iterable, Optional, Set

# ============================================================================
# HATA KODLARI VE ANLAMLI AÇIKLAMALARI (Entegrasyon Sabitleri)
# ============================================================================
ERROR_CODES = {
    "ERR_PY_ENV": "Python ortamı veya sanal ortam (venv) hatası. 'python3-venv' paketini ve bağımlılıkları kontrol edin.",
    "ERR_OLLAMA_SERVICE": "Ollama servisi çalışmıyor veya erişilemiyor. 'ollama serve' komutunu çalıştırın.",
    "ERR_MODEL_PULL": "Model indirilemedi. İnternet bağlantınızı ve disk alanınızı (en az 10GB) kontrol edin.",
    "ERR_API_KEYS": "API anahtarları eksik veya geçersiz. 'cache/keys.json' dosyasını doldurun."
}


def get_error_detail(error_code: str) -> str:
    """Belirtilen hata koduna ait kullanıcı dostu açıklama metnini döndürür."""
    return ERROR_CODES.get(error_code, f"Bilinmeyen hata kodu: {error_code}")


# ============================================================================
# JSON ŞEMA VE ARAÇ ÇAĞRISI DOĞRULAYICI (4B - 70B UYUMLU)
# ============================================================================
def _extract_balanced_brace_block(text: str, start_idx: int) -> Optional[str]:
    """start_idx konumundaki '{' karakterinden başlayarak eşleşen '}' kapanışına kadar dengeli bloğu çıkarır."""
    depth = 0
    in_string = False
    quote_char = ""
    escaped = False

    for idx in range(start_idx, len(text)):
        ch = text[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote_char:
                in_string = False
        else:
            if ch in ('"', "'"):
                in_string = True
                quote_char = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start_idx:idx + 1]
    return None


_TOOL_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")


def _strip_trailing_commas(block: str) -> str:
    """Removes trailing commas before '}' or ']' ONLY outside string literals."""
    out = []
    in_string = False
    quote_char = ""
    escaped = False
    n = len(block)
    for idx, ch in enumerate(block):
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote_char:
                in_string = False
            continue
        if ch in ('"', "'"):
            in_string = True
            quote_char = ch
            out.append(ch)
            continue
        if ch == ",":
            j = idx + 1
            while j < n and block[j] in " \t\r\n":
                j += 1
            if j < n and block[j] in "}]":
                continue
        out.append(ch)
    return "".join(out)


def _normalize_tool_dict(
    data: Any,
    allowed_set: Optional[Set[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Çözümlenen nesnenin geçerli bir araç çağrısı sözlüğü olup olmadığını doğrular."""
    if not isinstance(data, dict):
        return None
    tool_name = data.get("tool")
    if not isinstance(tool_name, str):
        return None
    tool_name = tool_name.strip()
    if not tool_name or not _TOOL_NAME_RE.match(tool_name):
        return None
    if allowed_set is not None and tool_name not in allowed_set:
        return None
    params = data.get("parameters")
    if not isinstance(params, dict):
        data = dict(data)
        data["parameters"] = {}
    else:
        data = dict(data)
    data["tool"] = tool_name
    return data


def _scan_text_for_tool_call(
    text: str,
    allowed_set: Optional[Set[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Metin içindeki tüm '{' konumlarını tarayıp derin iç-içe geçerli ilk araç JSON nesnesini döndürür."""
    decoder = json.JSONDecoder()
    pos = 0
    while True:
        idx = text.find("{", pos)
        if idx == -1:
            return None

        # 1. Standart JSON çözümü (keyfi derinlikte iç-içe nesneleri destekler)
        try:
            obj, _ = decoder.raw_decode(text, idx)
            valid = _normalize_tool_dict(obj, allowed_set=allowed_set)
            if valid is not None:
                return valid
        except json.JSONDecodeError:
            # 2. Yalnızca dış JSON geçersizse string-duyarlı trailing-comma temizliği & literal fallback
            block = _extract_balanced_brace_block(text, idx)
            if block:
                cleaned = _strip_trailing_commas(block)
                try:
                    obj = json.loads(cleaned)
                    valid = _normalize_tool_dict(obj, allowed_set=allowed_set)
                    if valid is not None:
                        return valid
                except json.JSONDecodeError:
                    try:
                        obj = ast.literal_eval(cleaned)
                        valid = _normalize_tool_dict(obj, allowed_set=allowed_set)
                        if valid is not None:
                            return valid
                    except Exception:
                        pass

        pos = idx + 1


def validate_tool_call(
    response: str,
    allowed_tools: Optional[Iterable[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Modelin döndürdüğü yanıt içerisinden JSON araç çağrısını ayıklar ve doğrular.
    - Kapalı ve kapanmamış <thinking>/<think>/<reasoning> bloklarını dışlar.
    - String-duyarlı trailing-comma temizliği uygular.
    - allowed_tools verilirse yalnızca kayıtlı araç adlarını kabul eder.
    """
    if not response or not isinstance(response, str):
        return None

    allowed_set = {str(t).strip() for t in allowed_tools if str(t).strip()} if allowed_tools is not None else None

    try:
        # 1. Kapalı düşünme bloklarını temizle
        cleaned_response = re.sub(
            r'<(?:thinking|think|reasoning)>.*?</(?:thinking|think|reasoning)>',
            '',
            response,
            flags=re.DOTALL | re.IGNORECASE
        )
        # 2. Kapanmamış düşünme bloklarını da dışla (yarım kalmış taslak JSON tetiklenmesin)
        cleaned_response = re.sub(
            r'<(?:thinking|think|reasoning)>.*$',
            '',
            cleaned_response,
            flags=re.DOTALL | re.IGNORECASE
        )

        # 3. Öncelik: Markdown kod blokları (```json ... ``` veya ``` ... ```)
        for match in re.finditer(r'```(?:json)?\s*(.*?)\s*```', cleaned_response, re.DOTALL | re.IGNORECASE):
            found = _scan_text_for_tool_call(match.group(1), allowed_set=allowed_set)
            if found is not None:
                return found

        # 4. Öncelik: Düz metin içindeki tüm JSON nesneleri
        return _scan_text_for_tool_call(cleaned_response, allowed_set=allowed_set)
    except Exception:
        return None