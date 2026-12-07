from fastapi import APIRouter

from app.api.routes import (
    ai,
    auth,
    conversations,
    customers,
    gaps,
    health,
    knowledge,
    quality,
    search,
    stream,
    tickets,
    tools,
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
api_router.include_router(gaps.router)
api_router.include_router(knowledge.router)
api_router.include_router(tools.router)
api_router.include_router(quality.router)
