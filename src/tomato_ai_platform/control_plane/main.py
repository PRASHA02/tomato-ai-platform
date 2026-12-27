"""Control plane as its own service: uvicorn control_plane.main:app --port 8001"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from common import store
from control_plane.admin import router


@asynccontextmanager
async def lifespan(app):
    await store.connect()
    yield
    await store.close()


app = FastAPI(title="Tomato Control Plane", lifespan=lifespan)
app.include_router(router)
