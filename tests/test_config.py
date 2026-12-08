from freebox_dns_control.config import Config, load_config


def test_config_from_dict_ignores_unknown_keys():
    raw = {
        "app": {"name": "Test", "unknown_key": "ignored"},
        "dns": {"bind_port": 5353, "also_unknown": 42},
        "web": {"port": 8085},
        "database": {"path": ":memory:"},
        "devices": {"static": {}, "discovery": {"enabled": True}},
        "services": {
            "youtube": {"label": "YouTube", "icon": "▶️", "domains": ["youtube.com"]}
        },
        "toggle": {"proxy_dns": "192.168.1.10"},
        "freebox": {"enabled": False},
        "extra_section": {"foo": "bar"},
    }
    cfg = Config.from_dict(raw)
    assert cfg.app.name == "Test"
    assert cfg.dns.bind_port == 5353
    assert cfg.web.port == 8085
    assert cfg.freebox.enabled is False
    assert cfg.services["youtube"].label == "YouTube"


def test_load_config_defaults(tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text("app:\n  name: DefaultTest\n")
    cfg = load_config(config_path)
    assert cfg.app.name == "DefaultTest"
    assert cfg.dns.bind_port == 5353
