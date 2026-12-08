# Freebox DNS Control

Contrôle parental via DNS : profils, quotas, plages horaires hebdo, blocages par service/appareil, intégration des filtres WiFi Freebox.

Dashboard web (FastAPI + vanilla JS), API REST, déploiement systemd sur une VM Ubuntu. Le repo source reste privé ; cette release publie uniquement l'archive du code.

## Démarrage rapide

```bash
pip install -r requirements.txt
cp config.yaml.example config.yaml  # si présent, sinon voir config.py
python -m freebox_dns_control.main
```

Voir `src/freebox_dns_control/` pour l'architecture (engine, quotas, devices, web).
