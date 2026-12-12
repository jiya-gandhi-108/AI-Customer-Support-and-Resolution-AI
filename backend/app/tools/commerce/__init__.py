"""Adapter selection: a connected `rest_commerce` integration wins; otherwise the mock adapter."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt
from app.models import Integration
from app.models.enums import IntegrationStatus
from app.tools.commerce.base import CommerceAdapter
from app.tools.commerce.mock import MockCommerceAdapter
from app.tools.commerce.rest import RestCommerceAdapter


async def get_adapter(db: AsyncSession, organization_id: uuid.UUID) -> CommerceAdapter:
    integ = await db.scalar(
        select(Integration).where(
            Integration.organization_id == organization_id,
            Integration.provider == "rest_commerce",
            Integration.status == IntegrationStatus.CONNECTED,
        )
    )
    if integ and integ.encrypted_credentials and integ.config.get("base_url"):
        raw = decrypt(integ.encrypted_credentials)
        try:
            import json

            api_key = json.loads(raw).get("api_key", "")
        except ValueError:
            api_key = raw  # credentials saved before Phase 8 were the bare key
        from app.integrations.netguard import BlockedHost, assert_public_host

        try:  # re-checked at use time: DNS can change after the integration was saved
            await assert_public_host(integ.config["base_url"])
        except BlockedHost as exc:
            from app.tools.commerce.base import CommerceError

            raise CommerceError(str(exc)) from None
        return RestCommerceAdapter(integ.config["base_url"], api_key)
    return MockCommerceAdapter(db, organization_id)
