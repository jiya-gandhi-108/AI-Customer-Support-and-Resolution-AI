"""Send agent and AI replies on email conversations through the workspace's SMTP integration (after commit)."""

import asyncio
import json
import uuid

from sqlalchemy import select

from app.core.crypto import decrypt
from app.core.logging import get_logger
from app.db.session import get_sessionmaker
from app.models import Conversation, Customer, Integration, Message
from app.models.enums import Channel, IntegrationStatus, MessageSender

log = get_logger("email")


def maybe_deliver(channel: Channel, org_id: uuid.UUID, message_id: uuid.UUID | None) -> None:
    """Schedule delivery for an outgoing message on an email conversation (no-op for other channels).

    Read `channel` and the ids before committing: ORM attributes may be expired afterwards."""
    if channel != Channel.EMAIL or message_id is None:
        return
    from app.services.ai_dispatch import run_after_commit

    run_after_commit(deliver, org_id, message_id, celery_task="email.deliver")


async def deliver(org_id: uuid.UUID, message_id: uuid.UUID) -> str:
    from app.integrations.providers import send_email

    async with get_sessionmaker()() as db:
        msg = await db.get(Message, message_id)
        if msg is None:
            return "missing"
        conv = await db.get(Conversation, msg.conversation_id)
        cust = await db.get(Customer, conv.customer_id)
        integ = await db.scalar(
            select(Integration).where(Integration.organization_id == org_id, Integration.provider == "email")
        )
        ann = dict(msg.ai_annotations or {})
        # Replying to a claimed address is safe: only its real owner reads it. It is never used for lookups.
        to = (cust.email or (cust.attributes or {}).get("claimed_email")) if cust else None
        if integ is None or integ.status != IntegrationStatus.CONNECTED or not integ.encrypted_credentials:
            ann["email_delivery"] = {
                "status": "not_configured",
                "detail": "Connect the Email integration to send replies",
            }
        elif not to:
            ann["email_delivery"] = {"status": "failed", "detail": "The customer has no email address"}
        else:
            last_in = await db.scalar(
                select(Message)
                .where(Message.conversation_id == conv.id, Message.sender_type == MessageSender.CUSTOMER)
                .order_by(Message.created_at.desc())
                .limit(1)
            )
            in_reply_to = (last_in.ai_annotations or {}).get("email_message_id") if last_in else None
            subject = conv.subject or "Your support request"
            subject = subject if subject.lower().startswith("re:") else f"Re: {subject}"
            try:
                from app.integrations.netguard import assert_public_host

                await assert_public_host((integ.config or {}).get("smtp_host") or "")
                mid = await asyncio.to_thread(
                    send_email,
                    integ.config or {},
                    json.loads(decrypt(integ.encrypted_credentials)),
                    to=to,
                    subject=subject,
                    body=msg.edited_text or msg.original_text,
                    in_reply_to=in_reply_to,
                )
                ann["email_delivery"] = {"status": "sent"}
                ann["email_message_id"] = mid
            except Exception as exc:  # noqa: BLE001 — recorded on the message for the agent to see
                log.warning("email_send_failed", error=f"{type(exc).__name__}: {exc}")
                ann["email_delivery"] = {"status": "failed", "detail": f"{type(exc).__name__}"}
        msg.ai_annotations = ann
        await db.commit()
        return ann["email_delivery"]["status"]
