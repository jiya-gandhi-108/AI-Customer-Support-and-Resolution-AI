"""Secure tool registry.

Every tool declares its argument schema, whether it changes state, the permission it needs, whether the AI may
call it, and its approval policy. `execute_tool` enforces, in order: argument validation → actor authorization →
customer/tenant scope → verified-identifier rule (AI only) → idempotency → approval gate → execution → audit.
The LLM never touches the database; it can only ask for a registered tool with validated arguments.
"""

import asyncio
import hashlib
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models import ApprovalRequest, ToolCall
from app.models.enums import ApprovalStatus, ToolCallStatus
from app.services import realtime
from app.services.audit import record_audit

Approval = Literal["never", "always", "policy"]
# What the AI acting on its own may do. Writes are limited to requests that land in an approval queue or are low-risk.
AI_PERMISSIONS = frozenset({"tools:execute_read", "tools:execute_write"})

_log = get_logger("tools")


@dataclass
class ToolContext:
    db: AsyncSession
    organization_id: uuid.UUID
    actor: Literal["ai", "user", "automation"]
    user_id: uuid.UUID | None = None
    permissions: frozenset[str] = frozenset()
    customer_id: uuid.UUID | None = None  # scope: tools may only touch this customer's data
    conversation_id: uuid.UUID | None = None
    execution_id: uuid.UUID | None = None
    verified: dict[str, set[str]] = field(default_factory=dict)  # entity type -> verified normalized values
    org_settings: dict = field(default_factory=dict)


@dataclass
class ToolOutcome:
    status: ToolCallStatus
    result: dict | None = None
    error: str | None = None
    tool_call_id: uuid.UUID | None = None
    approval_request_id: uuid.UUID | None = None
    reused: bool = False


class ToolDenied(Exception):
    pass


@dataclass
class PolicyDecision:
    needs_approval: bool
    risk: Literal["low", "medium", "high"] = "low"
    summary: str = ""
    evidence: dict = field(default_factory=dict)
    permission: str = "approvals:decide"
    block: str | None = None  # reason to refuse outright


Handler = Callable[[ToolContext, Any], Awaitable[dict]]
PolicyFn = Callable[[ToolContext, Any], Awaitable[PolicyDecision]]


@dataclass
class ToolSpec:
    name: str
    category: str
    description: str
    args: type[BaseModel]
    handler: Handler
    read_only: bool
    permission: str
    ai_allowed: bool = True
    approval: Approval = "never"
    policy: PolicyFn | None = None
    scoped_fields: tuple[str, ...] = ()  # argument names holding identifiers that must be verified for AI calls

    def describe(self) -> dict:
        return {
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "read_only": self.read_only,
            "permission": self.permission,
            "ai_allowed": self.ai_allowed,
            "approval": self.approval,
            "args_schema": self.args.model_json_schema(),
        }


REGISTRY: dict[str, ToolSpec] = {}


def register(spec: ToolSpec) -> ToolSpec:
    REGISTRY[spec.name] = spec
    return spec


def default_idempotency_key(ctx: ToolContext, tool: str, args: dict) -> str:
    """Same tool + same arguments in the same conversation = same operation (prevents double refunds)."""
    scope = str(ctx.conversation_id or ctx.customer_id or ctx.organization_id)
    digest = hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()[:24]
    return f"{scope}:{tool}:{digest}"


async def execute_tool(
    ctx: ToolContext, name: str, raw_args: dict, *, idempotency_key: str | None = None, timeout_s: float = 15.0
) -> ToolOutcome:
    spec = REGISTRY.get(name)
    if spec is None:
        return ToolOutcome(ToolCallStatus.BLOCKED, error=f"unknown tool '{name}'")
    try:
        args = spec.args.model_validate(raw_args)
    except ValidationError as exc:
        return ToolOutcome(ToolCallStatus.BLOCKED, error=f"invalid arguments: {exc.errors()[0]['msg']}")
    clean_args = args.model_dump(mode="json")

    # Authorization.
    if ctx.actor == "ai":
        if not spec.ai_allowed or spec.permission not in AI_PERMISSIONS:
            return await _record_blocked(ctx, spec, clean_args, "the AI is not allowed to use this tool")
        for f in spec.scoped_fields:
            value = clean_args.get(f)
            if value and str(value).upper() not in {v.upper() for v in ctx.verified.get(_entity_type(f), set())}:
                return await _record_blocked(
                    ctx, spec, clean_args, f"'{value}' has not been verified for this customer"
                )
    elif spec.permission not in ctx.permissions:
        raise ToolDenied(f"missing permission {spec.permission}")

    key = None if spec.read_only else (idempotency_key or default_idempotency_key(ctx, name, clean_args))
    if key:
        prior = await ctx.db.scalar(
            select(ToolCall).where(ToolCall.organization_id == ctx.organization_id, ToolCall.idempotency_key == key)
        )
        if prior is not None and prior.status not in (ToolCallStatus.FAILED, ToolCallStatus.BLOCKED):
            approval_id = await ctx.db.scalar(
                select(ApprovalRequest.id).where(ApprovalRequest.tool_call_id == prior.id)
            )
            return ToolOutcome(prior.status, prior.result, prior.error, prior.id, approval_id, reused=True)
        if prior is not None:  # retry of a failed attempt: reuse the row
            call = prior
            call.attempt += 1
            call.status, call.error, call.result = ToolCallStatus.EXECUTING, None, None
        else:
            call = None
    else:
        call = None

    decision = await spec.policy(ctx, args) if spec.policy else PolicyDecision(needs_approval=spec.approval == "always")
    if spec.approval == "always":
        decision.needs_approval = True
    if call is None:
        call = ToolCall(
            organization_id=ctx.organization_id,
            execution_id=ctx.execution_id,
            conversation_id=ctx.conversation_id,
            tool_name=name,
            is_state_changing=not spec.read_only,
            arguments=clean_args,
            status=ToolCallStatus.EXECUTING,
            idempotency_key=key,
            requested_by=ctx.actor,
            requested_by_user_id=ctx.user_id,
        )
        ctx.db.add(call)
    call.policy_decision = {
        "needs_approval": decision.needs_approval,
        "risk": decision.risk,
        "block": decision.block,
        "summary": decision.summary,
    }
    await ctx.db.flush()

    if decision.block:
        call.status, call.error = ToolCallStatus.BLOCKED, decision.block
        await _audit(ctx, spec, call, "blocked")
        return ToolOutcome(ToolCallStatus.BLOCKED, error=decision.block, tool_call_id=call.id)

    if decision.needs_approval:
        call.status = ToolCallStatus.AWAITING_APPROVAL
        approval = ApprovalRequest(
            organization_id=ctx.organization_id,
            tool_call_id=call.id,
            execution_id=ctx.execution_id,
            conversation_id=ctx.conversation_id,
            action_summary=decision.summary or f"Run {name}",
            risk_level=decision.risk,
            required_permission=decision.permission,
            evidence=decision.evidence,
            status=ApprovalStatus.PENDING,
            expires_at=datetime.now(UTC) + timedelta(days=3),
        )
        ctx.db.add(approval)
        await ctx.db.flush()
        await _audit(ctx, spec, call, "approval_requested", {"approval_request_id": str(approval.id)})
        await realtime.publish(
            ctx.organization_id,
            "approval.requested",
            {
                "id": str(approval.id),
                "conversation_id": str(ctx.conversation_id) if ctx.conversation_id else None,
                "summary": approval.action_summary,
            },
        )
        return ToolOutcome(
            ToolCallStatus.AWAITING_APPROVAL,
            result={"approval_request_id": str(approval.id), "summary": approval.action_summary},
            tool_call_id=call.id,
            approval_request_id=approval.id,
        )

    return await _run(ctx, spec, args, call, timeout_s)


async def _run(ctx: ToolContext, spec: ToolSpec, args: BaseModel, call: ToolCall, timeout_s: float) -> ToolOutcome:
    t0 = time.perf_counter()
    try:
        result = await asyncio.wait_for(spec.handler(ctx, args), timeout=timeout_s)
        call.status, call.result = ToolCallStatus.SUCCEEDED, result
    except TimeoutError:
        call.status, call.error = ToolCallStatus.FAILED, f"timed out after {timeout_s}s"
    except Exception as exc:  # recorded on the tool call; the caller decides how to proceed
        call.status, call.error = ToolCallStatus.FAILED, f"{type(exc).__name__}: {exc}"[:500]
    call.duration_ms = int((time.perf_counter() - t0) * 1000)
    # Observability: one structured line per tool call (arguments are not logged; ids and timing are).
    _log.info(
        "tool.call",
        tool=spec.name,
        status=call.status.value,
        duration_ms=call.duration_ms,
        attempt=call.attempt,
        organization_id=str(call.organization_id),
        conversation_id=str(call.conversation_id) if call.conversation_id else None,
        execution_id=str(call.execution_id) if call.execution_id else None,
        error=call.error,
    )
    await ctx.db.flush()
    await _audit(ctx, spec, call, call.status.value)
    return ToolOutcome(call.status, call.result, call.error, call.id)


async def run_approved(ctx: ToolContext, call: ToolCall) -> ToolOutcome:
    """Execute a tool call after a human approved it (approver's context)."""
    spec = REGISTRY[call.tool_name]
    call.status = ToolCallStatus.EXECUTING
    return await _run(ctx, spec, spec.args.model_validate(call.arguments), call, 15.0)


def _entity_type(field_name: str) -> str:
    return {
        "order_number": "order_id",
        "subscription_number": "subscription_id",
        "transaction_id": "transaction_id",
    }.get(field_name, field_name)


async def _record_blocked(ctx: ToolContext, spec: ToolSpec, args: dict, reason: str) -> ToolOutcome:
    call = ToolCall(
        organization_id=ctx.organization_id,
        execution_id=ctx.execution_id,
        conversation_id=ctx.conversation_id,
        tool_name=spec.name,
        is_state_changing=not spec.read_only,
        arguments=args,
        status=ToolCallStatus.BLOCKED,
        error=reason,
        requested_by=ctx.actor,
        requested_by_user_id=ctx.user_id,
    )
    ctx.db.add(call)
    await ctx.db.flush()
    await _audit(ctx, spec, call, "blocked")
    return ToolOutcome(ToolCallStatus.BLOCKED, error=reason, tool_call_id=call.id)


async def _audit(ctx: ToolContext, spec: ToolSpec, call: ToolCall, outcome: str, extra: dict | None = None) -> None:
    await record_audit(
        ctx.db,
        organization_id=ctx.organization_id,
        actor_type=ctx.actor,
        actor_user_id=ctx.user_id,
        action=f"tool.{spec.name}.{outcome}",
        entity_type="tool_call",
        entity_id=call.id,
        conversation_id=ctx.conversation_id,
        execution_id=ctx.execution_id,
        data={"arguments": call.arguments, "state_changing": not spec.read_only, "error": call.error, **(extra or {})},
    )
