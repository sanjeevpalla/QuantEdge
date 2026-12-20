from fastapi import FastAPI

from app.api import broker, health
from app.core.config import get_settings
from app.core.logging import configure_logging

configure_logging(get_settings().log_level)

app = FastAPI(title="QuantEdge", version="0.1.0", description="Paper-only NIFTY/BANKNIFTY options platform")
app.include_router(health.router)
app.include_router(broker.router)
