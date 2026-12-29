"""Every enabled source."""
from backend.app.ingestion.boards import configured_boards
from backend.app.ingestion.sources import ArbeitnowAdapter, RemotiveAdapter

ADAPTERS = {"remotive": RemotiveAdapter(), "arbeitnow": ArbeitnowAdapter(), **configured_boards()}
