import logging
import json
from app.utils.pii import redact_for_logging


class PiiSafeFormatter(logging.Formatter):
    def format(self, record):
        if isinstance(record.msg, dict):
            record.msg = json.dumps(redact_for_logging(record.msg))
        return super().format(record)


def setup_logging():
    handler = logging.StreamHandler()
    handler.setFormatter(PiiSafeFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
