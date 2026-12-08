import pytest

from freebox_dns_control.blocks.engine import BlockEngine
from freebox_dns_control.db.connection import init_db


@pytest.fixture
def engine(tmp_path):
    init_db(str(tmp_path / "test.db"))
    return BlockEngine()


def test_add_block(engine):
    bid = engine.add_block("service", "youtube", 15, "test")
    assert isinstance(bid, int)
    active = engine.list_active()
    assert len(active) == 1
    assert active[0].target_id == "youtube"


def test_is_blocked_service(engine):
    engine.add_block("service", "youtube", 15, "block youtube")
    assert engine.is_blocked(None, None, "www.youtube.com", "youtube") is True
    assert engine.is_blocked(None, None, "www.google.com", None) is False


def test_is_blocked_device(engine):
    mac = "aa:bb:cc:dd:ee:ff"
    engine.add_block("device", mac, 15, "block device")
    assert engine.is_blocked(mac, None, "example.com", None) is True
    assert engine.is_blocked("11:22:33:44:55:66", None, "example.com", None) is False


def test_remove_block(engine):
    bid = engine.add_block("service", "youtube", 15, "test")
    engine.remove_block(bid)
    assert engine.is_blocked(None, None, "www.youtube.com", "youtube") is False


def test_expired_block_not_active(engine):
    bid = engine.add_block("service", "youtube", -1, "expired")
    engine.cleanup_expired()
    assert engine.is_blocked(None, None, "www.youtube.com", "youtube") is False
    assert not any(b.id == bid for b in engine.list_active())
