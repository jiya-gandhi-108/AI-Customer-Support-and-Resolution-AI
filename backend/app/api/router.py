from fastapi import APIRouter

from app.api.routes import (
    ai,
    analytics,
    audit,
    auth,
    automation,
    conversations,
    customers,
    gaps,
    health,
    integrations,
    knowledge,
    notifications,
    quality,
    search,
    sla,
    stream,
    tickets,
    tools,
    widget_public,
    workspaces,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(workspaces.router)
api_router.include_router(customers.router)
api_router.include_router(tickets.router)
api_router.include_router(conversations.router)
api_router.include_router(search.router)
api_router.include_router(stream.router)
api_router.include_router(ai.router)
api_router.include_router(analytics.router)
api_router.include_router(audit.router)
api_router.include_router(gaps.router)
api_router.include_router(knowledge.router)
api_router.include_router(tools.router)
api_router.include_router(quality.router)
api_router.include_router(sla.router)
api_router.include_router(automation.router)
api_router.include_router(notifications.router)
api_router.include_router(widget_public.router)
api_router.include_router(integrations.router)
