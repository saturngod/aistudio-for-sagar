"""Start the bridge: `python -m studio_bridge`."""

import logging

import uvicorn

from .config import Settings
from .server import create_app


def main() -> None:
    settings = Settings.from_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    print(f"OpenAI base URL: http://{settings.host}:{settings.port}/v1")
    print("A browser window opens. Sign in to Google there once; the profile is saved.")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
