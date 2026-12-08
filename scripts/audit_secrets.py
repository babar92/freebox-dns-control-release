#!/usr/bin/env python3
"""Audit de secrets pour commits/push (projet public).

Scanne des fichiers (staging pre-commit, arbre complet pre-push, historique CI)
et échoue avec exit 1 si un secret est détecté. Aucun secret n'est hardcodé :
uniquement des patterns, par type de fichier.
"""
import re
import sys

# Patterns applicables aux fichiers de config (yaml/yml/env/conf)
YAML_PATTERNS = [
    (r'(?im)^\s*(app_token|admin_api_key|password|passwd|api_key|apikey|secret|bot_token|client_secret)\s*:\s*(?!\s*(?:null|["\']{2}\s*$|\$\{|<|your_|xxx|changeme))\S+',
     "champ secret en clair (config)"),
]

# Patterns applicables au code Python (affectations litterales)
PY_PATTERNS = [
    (r'(?i)\b(?:app_token|admin_api_key|password|passwd|api_key|apikey|secret|bot_token)\w*\s*=\s*["\'][A-Za-z0-9+/_=-]{16,}["\']',
     "secret en litteral (code)"),
]

# Patterns generiques, tous fichiers
GENERIC_PATTERNS = [
    (r'\b\d{8,10}:[A-Za-z0-9_-]{30,}\b', "token Telegram"),
    (r'\bAKIA[0-9A-Z]{16}\b', "clé AWS"),
    (r'-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----', "clé privée"),
    (r'\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.', "JWT"),
    (r'(?i)(?:token|secret|password|passwd|credential|api[_-]?key)\s*[=:]\s*["\'][A-Za-z0-9+/_=-]{24,}["\']',
     "secret potentiel (litteral long)"),
]


def scan(path: str, text: str) -> int:
    hits = 0
    low = path.lower()
    patterns = list(GENERIC_PATTERNS)
    if low.endswith((".yaml", ".yml", ".env", ".conf")):
        patterns += YAML_PATTERNS
    if low.endswith((".py", ".sh", ".js")):
        patterns += PY_PATTERNS
    for pattern, label in patterns:
        for m in re.finditer(pattern, text):
            line = text[:m.start()].count("\n") + 1
            print(f"SECRET DETECTE [{path}:{line}] {label}: {m.group(0)[:14]}***")
            hits += 1
    return hits


def main() -> int:
    files = sys.argv[1:]
    hits = 0
    from pathlib import Path
    for f in files:
        p = Path(f)
        if not p.is_file():
            continue
        try:
            hits += scan(f, p.read_text(errors="replace"))
        except OSError:
            pass
    if hits:
        print(f"AUDIT: {hits} secret(s) detecte(s) — commit/push REFUSE")
        print("Retire le secret (lire depuis config.yaml/.secrets), puis relance.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
