"""Résolution OUI : préfixe MAC -> constructeur, 100 % local (base IEEE).

La table ``oui(prefix, vendor)`` est peuplée une fois par le script
``scripts/build_oui.py`` depuis la liste ``manuf`` de Wireshark (~26 000
constructeurs). Aucune requête réseau au runtime : les préfixes sont chargés
une fois en mémoire (les mêmes pour toute la durée de vie du process) et
chaque MAC est résolue par correspondance du préfixe le plus long.

S'ajoute une heuristique prudente constructeur -> type d'appareil probable
(Appling/Samsung -> smartphone, Espressif -> IoT, Sony/Microsoft -> console…).
L'utilisateur garde le dernier mot : le type saisi manuellement prime toujours.
"""

from __future__ import annotations

from typing import Optional

from freebox_dns_control.db import connection as db_connection

# Cache process-lifetime : {prefix_hex: vendor}, prefixes triés par longueur décroissante.
_oui_by_prefix: Optional[dict[str, str]] = None
_prefix_lengths: Optional[list[int]] = None

# Heuristique prudente : mot-clé du constructeur -> type probable.
VENDOR_TYPE_HINTS: list[tuple[str, str]] = [
    ("apple", "smartphone/tablet/Mac"),
    ("samsung", "smartphone/tablet/TV"),
    ("google", "smartphone/Chromecast"),
    ("xiaomi", "smartphone/IoT"),
    ("huawei", "smartphone/IoT"),
    ("honor", "smartphone"),
    ("oneplus", "smartphone"),
    ("oppo", "smartphone"),
    ("realme", "smartphone"),
    ("motorola", "smartphone"),
    ("nokia", "smartphone"),
    ("espressif", "IoT (ESP)"),
    ("raspberry", "IoT/serveur"),
    ("tuya", "IoT domotique"),
    ("beken", "IoT"),
    ("sony", "console/TV"),
    ("nintendo", "console"),
    ("microsoft", "console/PC"),
    ("intel", "PC/serveur"),
    ("realtek", "PC/équipement"),
    ("qualcomm", "smartphone/routeur"),
    ("broadcom", "routeur/PC"),
    ("mediatek", "smartphone/TV"),
    ("netgear", "routeur"),
    ("tplink", "routeur/répéteur"),
    ("asus", "routeur/PC"),
    ("hp inc", "imprimante/PC"),
    ("hewlett", "imprimante"),
    ("canon", "imprimante"),
    ("brother", "imprimante"),
    ("epson", "imprimante"),
    ("logitech", "périphérique"),
    ("d-link", "routeur"),
    ("ubiquiti", "réseau"),
    ("azurewave", "module Wi-Fi"),
    ("wislink", "module réseau"),
    ("cAMEGA", "module réseau"),
    ("shenzhen", "électronique générique"),
    ("ecoflow", "IoT énergie"),
    ("philips", "IoT/éclairage"),
    ("sigfox", "IoT"),
    ("camsense", "IoT"),
]


def _hex(mac: str) -> str:
    return (mac or "").replace(":", "").replace("-", "").lower()


def _load() -> None:
    """Charge la table oui une seule fois par process."""
    global _oui_by_prefix, _prefix_lengths
    if _oui_by_prefix is not None:
        return
    db = db_connection.db
    if db is None:
        _oui_by_prefix = {}
        _prefix_lengths = []
        return
    with db.connect() as conn:
        rows = conn.execute("SELECT prefix, vendor FROM oui").fetchall()
    _oui_by_prefix = {(row[0] or "").lower(): row[1] for row in rows}
    _prefix_lengths = sorted({len(p) for p in _oui_by_prefix}, reverse=True)


def vendor_of(mac: str | None) -> str | None:
    """Constructeur du préfixe le plus long qui matche, sinon None."""
    _load()
    h = _hex(mac or "")
    if not h:
        return None
    if len(h) >= 2 and int(h[0:2], 16) & 0x02:
        return "Adresse MAC locale (LAA)"  # bit U/L : assignée localement, pas d'OUI
    if not _oui_by_prefix or not _prefix_lengths:
        return None
    for length in _prefix_lengths:
        if len(h) >= length and h[:length] in _oui_by_prefix:
            return _oui_by_prefix[h[:length]]
    return None


def type_hint(mac: Optional[str]) -> Optional[str]:
    """Type probable déduit du constructeur — indicatif, jamais définitif."""
    vendor = vendor_of(mac)
    if not vendor:
        return None
    low = vendor.lower()
    for needle, hint in VENDOR_TYPE_HINTS:
        if needle.lower() in low:
            return hint
    return None
