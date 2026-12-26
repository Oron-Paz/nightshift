from fastapi import APIRouter

from nightshift.context import AppContext


def create_router(context: AppContext) -> APIRouter:
    return APIRouter()
