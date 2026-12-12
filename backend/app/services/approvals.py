"""What happens after a person decides an approval request.

Approved: the tool already ran in the approver's context. The customer gets a short update built from the tool's
verified result, and that update goes through the same quality gate as any AI reply. If the gate doesn't pass, a
note is left for an agent instead and nothing is sent.

Rejected: nothing is sent automatically. Explaining a refusal is a person's job, so the conversation goes back to
the agents' queue with an internal note carrying the reviewer's reason.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.evaluation import DEFAULT_QUALITY, EvalContext, evaluate_response
from app.ai.facts import render_fact
from app.ai.providers import factory
from app.ai.providers.base import ReplyRequest
from app.models import (
    ApprovalRequest,
    Conversation,
    Customer,
    InternalNote,
    Message,
    Organization,
    ResponseQualityScore,
    Ticket,
    ToolCall,
)
from app.models.enums import (
    ConversationStatus,
    HandlingMode,
    MessageSender,
    QualityOutcome,
    TicketStatus,
)
from app.schemas.support import MessageOut
from app.services import realtime

CLOSED = (ConversationStatus.RESOLVED,)


async def after_approved(
    db: AsyncSession, org: Organization, approval: ApprovalRequest, call: ToolCall, result: dict | None
) -> dict:
    conv = await db.get(Conversation, call.conversation_id) if call.conversation_id else None
    if conv is None:
        return {"customer_notified": False, "reason": "no conversation"}
    fact = render_fact(call.tool_name, "succeeded", result, None)
    if not fact or conv.status in CLOSED:
        return {"customer_notified": False, "reason": "nothing to tell" if not fact else "conversation closed"}
    customer = await db.get(Customer, conv.customer_id)
    language = conv.language or org.default_language or "en"
    reply, meta = await factory.reply(
        ReplyRequest(
            kind="answer",
            language=language,
            customer_name=customer.name if customer else "",
            understanding_summary=f"Update after approval: {approval.action_summary}",
            facts=[fact],
            latest_customer_text="",
        )
    )
    settings = {**DEFAULT_QUALITY, **((org.settings or {}).get("ai", {}).get("quality", {}))}
    quality = evaluate_response(
        reply.text,
        EvalContext(
            customer_text=approval.action_summary,
            expected_language=language,
            reply_kind="answer",
            executed_tools={call.tool_name},
            facts=[fact],
        ),
        settings,
    )
    now = datetime.now(UTC)
    message_id: uuid.UUID | None = None
    sendable = quality["outcome"] == "pass" or (
        quality["outcome"] == "review" and settings.get("review_action") == "send"
    )
    if sendable:
        msg = Message(
            organization_id=org.id,
            conversation_id=conv.id,
            sender_type=MessageSender.AI,
            original_text=reply.text,
            language=reply.language,
            execution_id=call.execution_id,
            ai_annotations={
                "kind": "approval_update",
                "approval_id": str(approval.id),
                "tools": [{"tool": call.tool_name, "status": "succeeded"}],
                "quality": {"outcome": quality["outcome"], "score": quality["score"]},
                "provider": meta.provider,
            },
        )
        db.add(msg)
        await db.flush()
        await db.refresh(msg)
        message_id = msg.id
        from app.integrations.email_delivery import maybe_deliver

        maybe_deliver(conv.channel, org.id, msg.id)
        conv.last_message_at = now
        conv.status = ConversationStatus.WAITING_FOR_CUSTOMER
        ticket = await db.scalar(
            select(Ticket).where(Ticket.conversation_id == conv.id, Ticket.merged_into_id.is_(None))
        )
        if ticket and ticket.status == TicketStatus.WAITING_FOR_INTERNAL:
            from app.sla.engine import on_status_change

            ticket.status = TicketStatus.WAITING_FOR_CUSTOMER
            await on_status_change(db, ticket, TicketStatus.WAITING_FOR_INTERNAL, TicketStatus.WAITING_FOR_CUSTOMER)
        await realtime.publish(
            org.id,
            "message.created",
            {"conversation_id": str(conv.id), "message": MessageOut.model_validate(msg).model_dump(mode="json")},
        )
    else:
        db.add(
            InternalNote(
                organization_id=org.id,
                conversation_id=conv.id,
                is_ai_drafted=True,
                body=f"Approved and done: {fact}\nThe automatic customer update was held "
                f"({quality['outcome']}: {', '.join(quality['failed_checks']) or 'low score'}). "
                f"Draft:\n{reply.text}",
            )
        )
    db.add(
        ResponseQualityScore(
            organization_id=org.id,
            execution_id=call.execution_id,
            message_id=message_id,
            conversation_id=conv.id,
            draft_text=reply.text,
            overall_score=quality["score"],
            dimensions=quality["dimensions"],
            deterministic_checks=quality["checks"],
            failed_checks=quality["failed_checks"],
            suggestions=quality["suggestions"],
            outcome=QualityOutcome(quality["outcome"]),
            thresholds=quality["thresholds"],
            evaluator_model=quality["evaluator"],
        )
    )
    await realtime.publish(org.id, "conversation.updated", {"id": str(conv.id)})
    return {"customer_notified": message_id is not None, "quality": quality["outcome"]}


async def after_rejected(
    db: AsyncSession, org: Organization, approval: ApprovalRequest, call: ToolCall, reviewer_name: str
) -> None:
    conv = await db.get(Conversation, call.conversation_id) if call.conversation_id else None
    if conv is None:
        return
    db.add(
        InternalNote(
            organization_id=org.id,
            conversation_id=conv.id,
            is_ai_drafted=False,
            author_user_id=approval.decided_by_id,
            body=f"Approval rejected by {reviewer_name}: {approval.action_summary}\nReason: {approval.decision_note}\n"
            "The customer was told this was under review. Please reply to explain the outcome.",
        )
    )
    if conv.status not in CLOSED:
        conv.status = ConversationStatus.WAITING_FOR_AGENT
        conv.handling_mode = HandlingMode.HUMAN
    await realtime.publish(org.id, "conversation.updated", {"id": str(conv.id)})
