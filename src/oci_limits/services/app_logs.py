"""Bounded application logging; never enable SDK HTTP/wire logging."""

import json
import logging
import re
from collections import deque
from contextvars import ContextVar
from datetime import UTC, datetime
from threading import RLock

context = ContextVar("log_context", default=None)
sensitive_text = ContextVar("sensitive_log_text", default=())
LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}


def sanitize(value):
    text = str(value)
    for item in sensitive_text.get():
        if item:
            text = text.replace(item, "[REDACTED BODY]")
            text = text.replace(json.dumps(item)[1:-1], "[REDACTED BODY]")
    text = re.sub(
        r"-----BEGIN[^-]*-----.*?(?:-----END[^-]*-----|$)", "[REDACTED KEY]", text, flags=re.S
    )
    text = re.sub(
        r"(?i)\b(?:authorization|bearer|token|password|passphrase|fingerprint|key_file|key_content|signature)\b\s*[:= ]+[^\n,;]+",
        "[REDACTED CREDENTIAL]",
        text,
    )
    text = re.sub(r"\bocid1\.[\w.:-]+", "[REDACTED OCID]", text)
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[REDACTED EMAIL]", text)
    text = re.sub(r"(?:/Users/|/home/|[A-Za-z]:\\Users\\)[^\s,;]+", "[REDACTED PATH]", text)
    text = re.sub(r"https?://[^\s]+", "[REDACTED URL]", text)
    # Keep each event bounded even when the upstream error is unexpectedly large.
    return text[:1500]


class LogBuffer(logging.Handler):
    def __init__(self, capacity=2000):
        super().__init__()
        self.guard = RLock()
        self.entries = deque(maxlen=capacity)
        self.sequence = 0
        self.epoch = 0
        self.level_name = "INFO"

    def emit(self, record):
        with self.guard:
            self.sequence += 1
            fields = {**(context.get() or {}), **getattr(record, "fields", {})}
            self.entries.append(
                {
                    "id": self.sequence,
                    "time": datetime.now(UTC).isoformat(),
                    "level": record.levelname,
                    "message": sanitize(record.getMessage()),
                    "fields": {str(k): sanitize(v) for k, v in fields.items() if v is not None},
                }
            )

    def snapshot(self, after=0, epoch=None):
        with self.guard:
            reset = epoch is not None and epoch != self.epoch
            return {
                "entries": [dict(e) for e in reversed(self.entries) if reset or e["id"] > after],
                "cursor": self.sequence,
                "epoch": self.epoch,
                "reset": reset,
                "level": self.level_name,
                "capacity": self.entries.maxlen,
            }

    def clear(self):
        with self.guard:
            self.entries.clear()
            self.epoch += 1
            return self.snapshot()


buffer = LogBuffer()
logger = logging.getLogger("oci_limits.application")
logger.handlers = [buffer]
logger.propagate = False
logger.setLevel(logging.INFO)


def event(level, message, **fields):
    logger.log(LEVELS[level], message, extra={"fields": fields})


def set_level(level):
    with buffer.guard:
        buffer.level_name = level
        logger.setLevel(LEVELS[level])
    event(level, "Application logging level changed", logging_level=level)
    return buffer.snapshot()
