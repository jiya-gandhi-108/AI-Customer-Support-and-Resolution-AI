"""Append-only, hash-chained audit log writer."""

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


def _canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def compute_row_hash(prev_hash: str | None, payload: dict[str, Any]) -> str:
    return hashlib.sha256(((prev_hash or "") + _canonical(payload)).encode()).hexdigest()


async def record_audit(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID | None,
    actor_type: str,
    action: str,
    actor_user_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: str | uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    execution_id: uuid.UUID | None = None,
    data: dict[str, Any] | None = None,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> AuditLog:
    # Serialize writers per organization so the hash chain never forks.
    lock_key = str(organization_id or "platform")
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"audit:{lock_key}"})
    prev_q = select(AuditLog.row_hash).order_by(AuditLog.id.desc()).limit(1)
    prev_q = (
        prev_q.where(AuditLog.organization_id == organization_id)
        if organization_id
        else prev_q.where(AuditLog.organization_id.is_(None))
    )
    prev_hash = await db.scalar(prev_q)

    created_at = datetime.now(UTC)
    payload = {
        "organization_id": str(organization_id) if organization_id else None,
        "created_at": created_at.isoformat(),
        "actor_type": actor_type,
        "actor_user_id": str(actor_user_id) if actor_user_id else None,
        "action": action,
        "entity_type": entity_type,
        "entity_id": str(entity_id) if entity_id else None,
        "conversation_id": str(conversation_id) if conversation_id else None,
        "execution_id": str(execution_id) if execution_id else None,
        "data": data or {},
    }
    entry = AuditLog(
        organization_id=organization_id,
        created_at=created_at,
        actor_type=actor_type,
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=payload["entity_id"],
        conversation_id=conversation_id,
        execution_id=execution_id,
        data=data or {},
        ip_address=ip_address if ip_address and ip_address != "unknown" else None,
        request_id=request_id,
        prev_hash=prev_hash,
        row_hash=compute_row_hash(prev_hash, payload),
    )
    db.add(entry)
    await db.flush()
    return entry


async def verify_chain(db: AsyncSession, organization_id: uuid.UUID) -> tuple[bool, int | None]:
    """Recompute the chain. Returns (ok, first_broken_id)."""
    rows = (
        await db.scalars(select(AuditLog).where(AuditLog.organization_id == organization_id).order_by(AuditLog.id))
    ).all()
    prev = None
    for row in rows:
        payload = {
            "organization_id": str(row.organization_id) if row.organization_id else None,
            "created_at": row.created_at.astimezone(UTC).isoformat(),
            "actor_type": row.actor_type,
            "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "conversation_id": str(row.conversation_id) if row.conversation_id else None,
            "execution_id": str(row.execution_id) if row.execution_id else None,
            "data": row.data or {},
        }
        if row.prev_hash != prev or row.row_hash != compute_row_hash(prev, payload):
            return False, row.id
        prev = row.row_hash
    return True, None
