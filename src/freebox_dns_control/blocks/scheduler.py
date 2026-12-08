import asyncio
import logging

from freebox_dns_control.blocks.engine import BlockEngine

logger = logging.getLogger(__name__)


async def cleanup_expired_blocks(engine: BlockEngine, interval: int = 60):
    while True:
        await asyncio.sleep(interval)
        try:
            engine.cleanup_expired()
            logger.debug("Expired blocks cleaned up")
        except Exception:
            logger.exception("Block cleanup failed")
