"""اجرای پنل: python -m app.run"""
import uvicorn

from . import core
from .main import app


def main() -> None:
    cfg = core.load_config()
    uvicorn.run(app, host=cfg["host"], port=int(cfg["port"]),
                log_level="info")


if __name__ == "__main__":
    main()
