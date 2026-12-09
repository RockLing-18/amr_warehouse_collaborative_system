import logging

import uvicorn

from .app import create_app
from .config import get_settings

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    if settings.environment == "production" and not settings.secure_cookies:
        raise SystemExit("生产环境必须启用 CLOUD_SECURE_COOKIES=true")
    uvicorn.run(create_app(settings), host="0.0.0.0", port=9000)
