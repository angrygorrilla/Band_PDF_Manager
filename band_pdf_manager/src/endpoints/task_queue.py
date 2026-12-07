"""How the worker's tasks (read a score, save its parts) are run (plan step G4 in GCP_SERVERLESS_PLAN.md).

BPM_QUEUE picks:
- "memory" (the default): a queue and a worker thread in this process (pdf_endpoint.data_queue). For
  development, and the one-container setup of step G1.
- "cloudtasks": each task is a Cloud Tasks HTTP task that calls this same service back, at
  POST <BPM_SERVICE_URL>/tasks/<kind> with {"job_id": ...}, carrying an OIDC token for the invoker service
  account. The hosted app uses this: Cloud Run keeps no thread running between requests.

Settings for "cloudtasks":
- BPM_TASKS_QUEUE: the queue, projects/<project>/locations/<region>/queues/<name>
- BPM_SERVICE_URL: this service's URL, eg. https://api-xxxx.a.run.app (the tasks' target and token audience)
- BPM_TASKS_INVOKER: the service account Cloud Tasks and Cloud Scheduler sign their calls as

The task and cleanup routes accept only a Google-signed token for BPM_TASKS_INVOKER with that audience.
"""
import base64
import json
import os

MODES = ("memory", "cloudtasks")
DISPATCH_DEADLINE = "1800s"  # Cloud Tasks waits up to 30 minutes for an HTTP task
API = "https://cloudtasks.googleapis.com/v2"


class TaskError(Exception):
    pass


def mode():
    value = os.environ.get("BPM_QUEUE", "memory").strip().lower()
    if value not in MODES:
        raise ValueError(f"BPM_QUEUE must be one of {', '.join(MODES)}, not {value!r}")
    return value


def _setting(name):
    value = os.environ.get(name)
    if not value:
        raise TaskError(f"BPM_QUEUE=cloudtasks needs {name}")
    return value


_session = None


def session():
    global _session
    if _session is None:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        _session = AuthorizedSession(credentials)
    return _session


def task_body(kind, job_id):
    """The Cloud Tasks task for one piece of work."""
    service_url = _setting("BPM_SERVICE_URL").rstrip("/")
    return {"task": {
        "dispatchDeadline": DISPATCH_DEADLINE,
        "httpRequest": {
            "httpMethod": "POST",
            "url": f"{service_url}/tasks/{kind}",
            "headers": {"Content-Type": "application/json"},
            "body": base64.b64encode(json.dumps({"job_id": job_id}).encode()).decode("ascii"),
            "oidcToken": {"serviceAccountEmail": _setting("BPM_TASKS_INVOKER"), "audience": service_url},
        },
    }}


def create(kind, job_id):
    """Queue one task in Cloud Tasks."""
    queue = _setting("BPM_TASKS_QUEUE")
    resp = session().post(f"{API}/{queue}/tasks", json=task_body(kind, job_id), timeout=30)
    if resp.status_code != 200:
        raise TaskError(f"Cloud Tasks refused the {kind} task for job {job_id}: HTTP {resp.status_code} "
                        f"{resp.text[:300]}")


def caller_allowed(authorization):
    """Whether a call to a task or cleanup route comes from Cloud Tasks or Cloud Scheduler: a Google-signed
    OIDC token for BPM_TASKS_INVOKER, made for this service. False when cloudtasks is not set up."""
    invoker, audience = os.environ.get("BPM_TASKS_INVOKER"), os.environ.get("BPM_SERVICE_URL")
    if not invoker or not audience or not authorization or not authorization.startswith("Bearer "):
        return False
    from google.auth.transport.requests import Request
    from google.oauth2 import id_token

    try:
        claims = id_token.verify_oauth2_token(authorization[len("Bearer "):], Request(),
                                              audience=audience.rstrip("/"))
    except ValueError:
        return False
    return claims.get("email") == invoker and claims.get("email_verified") is True
