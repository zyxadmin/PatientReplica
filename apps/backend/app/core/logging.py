import json
import logging
import sys
from datetime import UTC, datetime

from app.core.config import Settings

logger = logging.getLogger("patient_replica")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "level": record.levelname,
                "event": record.getMessage(),
                **getattr(record, "fields", {}),
            },
            ensure_ascii=False,
        )


def configure_logging(settings: Settings) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.handlers = [handler]
    logger.setLevel(settings.log_level)
    logger.propagate = False
    # The server's default access log includes the unfiltered query string.
    logging.getLogger("uvicorn.access").disabled = True
    # An upstream server may echo query text or credentials in response headers.
    logging.getLogger("httpcore").setLevel(logging.WARNING)
