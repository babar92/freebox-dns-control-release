# Freebox DNS Control

Contrôle parental complet piloté par le DNS d'une Freebox (Delta) : profils, quotas, plages horaires, blocages par service/appareil, intégration des filtres WiFi et dashboard web temps réel.

> Déployé en production sur une VM Ubuntu 24.04 (systemd) **hébergée sur la Freebox Delta elle-même** (fonction VM de la Freebox, la box servant d'hyperviseur/NAS) — le DNS Control tourne donc physiquement sur le routeur du réseau, pas sur une machine distante. Le repo source reste privé ; ce repo publie uniquement des releases (snapshot du code).

## Fonctionnalités

- **Profils** : regroupement d'appareils (MAC) par personne, quota journalier global par profil
- **Blocage par service** : classification DNS des domaines (TikTok, Instagram, Roblox, Steam, YouTube…) avec patterns CDN régionaux
- **Règles temporaires ou permanentes** : blocage de service/appareil pour N minutes ou illimité
- **Plages hebdomadaires** : fenêtres d'accès par service (`service_schedules`, bitmask 7 jours) et limites journalières par profil (`profile_daily_schedules`)
- **Quotas** : minutes/jour consommées, bonus, pause manuelle, remise à zéro
- **Intégration Freebox** : sync des appareils via l'API Freebox (`/lan/browser/pub/`), baux DHCP, filtres WiFi par MAC — avec garde anti-orphelins et watchdog
- **Dashboard** : requêtes DNS live (classées/bloquées), quotas, profils, règles, plannings, capture de trafic
- **Audit** : hooks `pre-commit`/`pre-push` + CI GitHub Actions (`scripts/audit_secrets.py`) qui bloquent tout commit/push contenant un secret

## Architecture

```
[LAN devices] --> DNS (port 53, VM) --> matcher services (domaines/patterns)
                                         |
                              engine.is_blocked(MAC, domain)
                                         |
              blocks (device/service) + quotas + schedules + profils
                                         |
                         SQLite (data/freebox_dns.db)
                                         |
FastAPI (web/api.py) <--- dashboard (static/ + templates/)
FreeboxAPI (devices/freebox_api.py) <--> Freebox (DHCP, WiFi filters)
```

- `src/freebox_dns_control/blocks/` — moteur : `is_blocked`, règles, schedules, quotas
- `src/freebox_dns_control/dns/` — serveur DNS (réponses, classement, logs)
- `src/freebox_dns_control/devices/` — découverte d'appareils, API Freebox
- `src/freebox_dns_control/web/` — FastAPI, REST + dashboard (auth par `X-Admin-Key` hors 127.0.0.1/WG)
- `src/freebox_dns_control/wifi/` — filtres WiFi Freebox par MAC
- `scripts/` — watchdogs (filtres orphelins, audit secrets)

## API (extrait)

```
GET  /api/devices                 liste appareils + profils
POST /api/devices/{mac}/block     coupe un appareil (duration_minutes: 0 = illimité)
POST /api/devices/{mac}/unblock   rétablit
POST /api/block-rules             blocage service (tiktok, instagram...) par profil
GET  /api/quotas?profile_id=5     quota journalier (used/limit)
POST /api/quotas                  fixe la limite (limit_minutes: 0 = illimité)
GET  /api/service-schedules       plages hebdo par service
POST /api/profile-schedules       limites journalières par profil (bitmask lun-dim)
POST /api/sync/freebox            resynchronise les appareils avec la Freebox
GET  /api/recent-actions          actions récentes (traçabilité)
```

Écritures protégées par header `X-Admin-Key` (sauf loopback / WireGuard).

## Installation

```bash
# VM Ubuntu 24.04
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

`config.yaml` : `dns` (app_id, app_token ou token_path vers `.secrets/freebox_token.txt`, mode 600), `database.path`, `admin_api_key`, `services` (domaines par service). Aucun secret versionné : token et clef admin vivent sur la machine uniquement. Puis l'unit systemd (`systemd/`) et le DHCP de la Freebox doit servir la VM comme DNS primaire.

## Test

```bash
pytest tests/
```
