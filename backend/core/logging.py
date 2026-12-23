"""سجلات JSON إلى المخرج القياسي (ARCHITECTURE 9). لا مبالغ ولا أسماء أفراد."""

import json
import logging

from core import time

_EXTRA_KEYS = ("user", "path", "method", "status", "error_code", "duration_ms")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": time.now().isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in _EXTRA_KEYS:
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)
