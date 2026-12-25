"""
Central Installation ID normalizer, classifier, and product-compatibility validator.
Mirrors D:\\NEXTORA-POS-MANAGER\\packages\\license-core\\installation-id.ts so all
three Nextora applications validate identifiers identically.
"""
import re
from dataclasses import dataclass
from typing import Optional

ID_CHAR_CLASS = '0-9A-HJKMNP-TV-Z'
MAX_IDENTIFIER_LENGTH = 60

REGEX_MODERN_MOBILE_GROUPED = re.compile(rf'^NM-M(-[{ID_CHAR_CLASS}]{{4}}){{3}}$')
REGEX_MODERN_MOBILE_ALPHANUM = re.compile(r'^NM-M-[0-9A-Z]{8,24}$')
REGEX_LEGACY_MOBILE = re.compile(r'^NXD-MOB-[0-9A-Z]{8,32}$')

REGEX_MODERN_DESKTOP_GROUPED = re.compile(rf'^NM-D(-[{ID_CHAR_CLASS}]{{4}}){{3}}$')
REGEX_MODERN_DESKTOP_ALPHANUM = re.compile(r'^NM-D-[0-9A-Z]{8,24}$')
REGEX_LEGACY_DESKTOP_GROUPED = re.compile(rf'^NM(-[{ID_CHAR_CLASS}]{{4}}){{3}}$')
REGEX_LEGACY_DESKTOP_UNGROUPED = re.compile(rf'^NM-[{ID_CHAR_CLASS}]{{12}}$')
REGEX_LEGACY_GENERIC = re.compile(rf'^[A-Z0-9]{{2,10}}(-[{ID_CHAR_CLASS}]{{4}}){{3}}$')

MOBILE_PRODUCT_CODES = frozenset({'NXMV', 'NEXTORA_MINI_POS', 'NEXTORA_MOBILE'})
DESKTOP_PRODUCT_CODES = frozenset({'NXMP', 'NEXTORA_DESKTOP'})


@dataclass(frozen=True)
class DeviceIdClassification:
    valid: bool
    platform: Optional[str]  # 'mobile' | 'legacy-mobile' | 'desktop' | 'legacy-desktop' | None
    canonical_platform: Optional[str]  # 'mobile' | 'desktop' | None
    normalized: str


def normalize_identifier(value: str) -> str:
    if not isinstance(value, str):
        return ''
    return re.sub(r'\s+', '', value.strip().upper())


def classify_device_id(value: str) -> DeviceIdClassification:
    normalized = normalize_identifier(value)
    if not normalized or len(normalized) > MAX_IDENTIFIER_LENGTH:
        return DeviceIdClassification(False, None, None, normalized)

    # Reject wildcard or reserved reviewer identifiers for device-bound licences
    if normalized in {'*', 'GOOGLE_PLAY_REVIEW', 'PLAY_STORE_REVIEW'}:
        return DeviceIdClassification(False, None, None, normalized)

    if REGEX_MODERN_MOBILE_GROUPED.match(normalized) or REGEX_MODERN_MOBILE_ALPHANUM.match(normalized):
        return DeviceIdClassification(True, 'mobile', 'mobile', normalized)
    if REGEX_LEGACY_MOBILE.match(normalized):
        return DeviceIdClassification(True, 'legacy-mobile', 'mobile', normalized)
    if REGEX_MODERN_DESKTOP_GROUPED.match(normalized) or REGEX_MODERN_DESKTOP_ALPHANUM.match(normalized):
        return DeviceIdClassification(True, 'desktop', 'desktop', normalized)
    if REGEX_LEGACY_DESKTOP_GROUPED.match(normalized) or REGEX_LEGACY_DESKTOP_UNGROUPED.match(normalized):
        return DeviceIdClassification(True, 'legacy-desktop', 'desktop', normalized)
    if REGEX_LEGACY_GENERIC.match(normalized):
        # Note: generic legacy product-prefixed IDs (e.g. NXMV-ZZ9...) are treated as legacy-compatible
        return DeviceIdClassification(True, 'legacy-desktop', None, normalized)

    return DeviceIdClassification(False, None, None, normalized)


def is_valid_installation_id(value: str) -> bool:
    return classify_device_id(value).valid


def canonical_product_code(product_code: str) -> str:
    code = normalize_identifier(product_code)
    if code in MOBILE_PRODUCT_CODES:
        return 'NEXTORA_MINI_POS'
    if code in DESKTOP_PRODUCT_CODES:
        return 'NEXTORA_DESKTOP'
    return code or 'NEXTORA_MINI_POS'


def check_installation_product_compatibility(installation_id: str, product_code: str) -> tuple[bool, str]:
    cls = classify_device_id(installation_id)
    if not cls.valid:
        return False, (
            'Invalid Installation ID format. Expected e.g. NM-M-XXXX-XXXX-XXXX (mobile), '
            'NXD-MOB-... (legacy mobile), or NM-D-XXXX-XXXX-XXXX / NM-XXXX-XXXX-XXXX (desktop).'
        )

    canon = canonical_product_code(product_code)
    if canon == 'NEXTORA_MINI_POS' and cls.canonical_platform == 'desktop':
        return False, (
            f'Installation ID {cls.normalized} belongs to a Desktop device, '
            f'which cannot be bound to mobile product {product_code}.'
        )
    if canon == 'NEXTORA_DESKTOP' and cls.canonical_platform == 'mobile':
        return False, (
            f'Installation ID {cls.normalized} belongs to a Mobile device, '
            f'which cannot be bound to desktop product {product_code}.'
        )
    return True, ''
