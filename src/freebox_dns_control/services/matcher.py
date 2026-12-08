from dataclasses import asdict
from typing import Optional, Dict, List, Any


class ServiceMatcher:
    def __init__(self, services: Dict[str, Any]):
        self.services = services

    def _domains(self, cfg: Any) -> list[str]:
        if isinstance(cfg, dict):
            return cfg.get("domains", [])
        if hasattr(cfg, "domains"):
            return cfg.domains
        if hasattr(cfg, "__dataclass_fields__"):
            return asdict(cfg).get("domains", [])
        return []

    def _attr(self, cfg: Any, key: str) -> Any:
        if isinstance(cfg, dict):
            return cfg.get(key)
        return getattr(cfg, key, None)

    def match(self, domain: str) -> Optional[str]:
        domain = domain.lower()
        for key, cfg in self.services.items():
            for suffix in self._domains(cfg):
                suffix = suffix.lower()
                if domain == suffix or domain.endswith(f".{suffix}"):
                    return key
        return None

    def list_services(self) -> List[Dict]:
        return [
            {"key": k, "label": self._attr(v, "label"), "icon": self._attr(v, "icon") or ""}
            for k, v in self.services.items()
        ]
