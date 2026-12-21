"""Transactional Outbox + optional Redis notification stream for reliable Master->Gateway dispatch."""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.models import OutboxEvent, utcnow

logger = logging.getLogger("computegrid.outbox")


class OutboxDispatcher:
    """Persists dispatch intents in DB outbox and optionally publishes notifications to Redis stream."""

    def __init__(self) -> None:
        self._redis: Any = None
        self._redis_checked: bool = False

    async def _get_redis(self) -> Any:
        if not settings.redis_url:
            return None
        if self._redis is not None:
            return self._redis
        if self._redis_checked:
            return None
        self._redis_checked = True
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(settings.redis_url, decode_responses=True)
            await client.ping()
            self._redis = client
            logger.info("Connected to Redis dispatch notification stream (%s)", settings.redis_url)
            return self._redis
        except Exception as exc:
            logger.warning("Redis unavailable (%s); continuing with in-process outbox delivery", exc)
            return None

    async def close(self) -> None:
        if self._redis is not None:
            try:
                await self._redis.aclose()
            except Exception as exc:
                logger.debug("Ignoring Redis close error: %s", exc)
            self._redis = None

    async def enqueue(
        self,
        session: AsyncSession,
        *,
        topic: str,
        payload: dict[str, Any],
        site_id: str | None = None,
        node_id: str | None = None,
    ) -> OutboxEvent:
        """Stage an outbox record inside the caller's open DB transaction."""
        row = OutboxEvent(
            topic=topic,
            site_id=site_id,
            node_id=node_id,
            payload_json=json.dumps(payload, ensure_ascii=False),
            status="pending",
        )
        session.add(row)
        await session.flush()
        return row

    async def notify_stream(self, event: OutboxEvent) -> None:
        r = await self._get_redis()
        if r is None:
            return
        try:
            await r.xadd(
                "cg:dispatch_events",
                {
                    "outbox_id": str(event.id),
                    "topic": event.topic,
                    "site_id": event.site_id or "",
                    "node_id": event.node_id or "",
                },
                maxlen=5000,
                approximate=True,
            )
        except Exception as exc:
            logger.debug("Redis XADD notification skipped: %s", exc)

    async def mark_dispatched(self, session: AsyncSession, event_id: int) -> None:
        row = await session.get(OutboxEvent, event_id)
        if row and row.status == "pending":
            row.status = "dispatched"
            row.dispatched_at = utcnow()
            await session.commit()

    async def drop_pending_for_reset(self, session: AsyncSession) -> int:
        res = await session.execute(select(OutboxEvent).where(OutboxEvent.status == "pending"))
        rows = list(res.scalars().all())
        now = utcnow()
        for r in rows:
            r.status = "dropped"
            r.dispatched_at = now
        await session.commit()
        return len(rows)


outbox_dispatcher = OutboxDispatcher()
