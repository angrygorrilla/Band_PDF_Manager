"""Logs that can be searched and alerted on.

event() logs something worth counting, under a name that stays the same ("job_failed"), with its details in fields
of their own. On Cloud Run every log line is written as JSON, which Cloud Logging reads: the fields are then
jsonPayload.event, jsonPayload.job and so on, for alerts (README, "When something fails"). Anywhere else the lines
are plain text, and the message says it all.
"""
import json
import logging
import os

PLAIN = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class JsonFormatter(logging.Formatter):
    """One line of JSON for each record, with the names Cloud Logging knows: severity and message."""

    def format(self, record):
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + self.formatException(record.exc_info)
        return json.dumps({**getattr(record, "event_fields", {}), "severity": record.levelname, "message": message,
                           "logger": record.name}, default=str)


def set_up_logging():
    formatter = JsonFormatter() if os.environ.get("K_SERVICE") else logging.Formatter(PLAIN)  # Cloud Run sets it
    logging.basicConfig(level=logging.INFO)
    for handler in logging.getLogger().handlers:
        handler.setFormatter(formatter)


def event(log, level, name, message, *args, exc_info=None, **fields):
    """Log message % args. fields are what the message says, to search by; those that are None are left out."""
    kept = {k: v for k, v in fields.items() if v is not None}
    log.log(level, message, *args, exc_info=exc_info, extra={"event_fields": {**kept, "event": name}})


def job_failed(log, job_id, step, reason, level=logging.ERROR, error=None):
    """A job that has ended without its parts saved. step: "upload", "read" or "save"; reason: what its owner is
    told; error: the exception behind it, if there was one."""
    cause = error and (error.__cause__ or error)
    event(log, level, "job_failed", "job %s failed during %s: %s", job_id, step, reason, exc_info=error,
          job=job_id, step=step, reason=reason, error=type(cause).__name__ if cause else None)
