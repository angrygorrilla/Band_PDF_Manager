"""Deploy Band PDF Manager to Google Cloud (plan step G5 in GCP_SERVERLESS_PLAN.md).

Two parts, both safe to run again:

    setup   once, and after changing it: turns on the APIs, makes the service accounts and their roles,
            Firestore and its indexes, the bucket (lifecycle rule, CORS), the secrets, the Artifact
            Registry repository and the Cloud Tasks queue
    deploy  each release: builds and pushes the API image, deploys it to Cloud Run, points the cleanup
            schedule at it, then builds the frontend and deploys it to Firebase Hosting
    allow   who may use the app: shows the allow list, or changes it with --add and --remove. The list
            is a secret, not in the repository; the API reads a new list within a minute

Run from the repository root, with the Google Cloud CLI logged in as a project owner, Docker Desktop
running, and the Firebase CLI available through npx:

    .venv\\Scripts\\python deploy\\deploy.py setup --dry-run     # print the commands, run nothing
    .venv\\Scripts\\python deploy\\deploy.py setup
    .venv\\Scripts\\python deploy\\deploy.py allow --add librarian@example.com   # before the first deploy
    .venv\\Scripts\\python deploy\\deploy.py deploy

--test-mode deploys the API with BPM_VISION_MODE=recorded, so it reads only the recorded test scores and
uses no Vision quota. Some steps cannot be scripted (Auth0, the OAuth client, Firebase on the project, the
budget): see "Before the first deploy" in SERVERLESS_PROGRESS.md.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
APIS = ["run.googleapis.com", "artifactregistry.googleapis.com", "firestore.googleapis.com",
        "cloudtasks.googleapis.com", "cloudscheduler.googleapis.com", "secretmanager.googleapis.com",
        "storage.googleapis.com", "iamcredentials.googleapis.com", "vision.googleapis.com",
        "drive.googleapis.com", "monitoring.googleapis.com", "firebasehosting.googleapis.com"]
LIFECYCLE_DAYS = 15  # anything under work/ older than this is deleted, whatever the app did
ALLOWED_USERS_FILE = "/var/bpm/allow/allowed_users.txt"  # where the allow list secret is mounted


class Config:
    def __init__(self, project, region="us-east1", service="api", test_mode=False):
        self.project, self.region, self.service, self.test_mode = project, region, service, test_mode
        self.bucket = f"{project}-jobs"
        self.queue = "bpm-tasks"
        self.repository = "bpm"
        self.api_account = f"bpm-api@{project}.iam.gserviceaccount.com"
        self.invoker_account = f"bpm-tasks@{project}.iam.gserviceaccount.com"
        self.client_secret = "bpm-google-client"
        self.key_secret = "bpm-token-key"
        self.allow_secret = "bpm-allowed-users"
        self.scheduler_job = "bpm-cleanup"
        self.site_origins = [f"https://{project}.web.app", f"https://{project}.firebaseapp.com"]

    @property
    def queue_path(self):
        return f"projects/{self.project}/locations/{self.region}/queues/{self.queue}"

    def image(self, tag):
        return f"{self.region}-docker.pkg.dev/{self.project}/{self.repository}/api:{tag}"

    def env_vars(self, service_url=None):
        values = {
            "BPM_STORE": "firestore", "BPM_FILES": "gcs", "BPM_BUCKET": self.bucket, "BPM_QUEUE": "cloudtasks",
            "BPM_TASKS_QUEUE": self.queue_path, "BPM_TASKS_INVOKER": self.invoker_account,
            "BPM_GCP_PROJECT": self.project, "BPM_OCR": "vision",
            "BPM_VISION_MODE": "recorded" if self.test_mode else "live",
            "FRONTEND_ORIGINS": ",".join(self.site_origins),
            "TOKEN_KEY_PATH": "/var/bpm/key/token_enc.key",
            "GOOGLE_CLIENT_SECRETS": "/var/bpm/client/google_web_client.json",
            "BPM_ALLOWED_USERS_FILE": ALLOWED_USERS_FILE,
        }
        if service_url:
            values["BPM_SERVICE_URL"] = service_url
        return values


class Runner:
    """Runs (or, with dry_run, prints) commands. exists() asks whether something is already there."""

    def __init__(self, dry_run=False, gcloud=None):
        self.dry_run = dry_run
        self.gcloud = gcloud or find_gcloud()
        self.commands = []

    def _command(self, args):
        if args[0] == "gcloud":
            return [self.gcloud] + args[1:]
        # npm and npx are .cmd files on Windows, which subprocess finds only by their full path
        return [shutil.which(args[0]) or args[0]] + args[1:]

    def run(self, args, stdin=None, cwd=None, env=None, capture=False):
        self.commands.append(args)
        shown = " ".join(a if " " not in a else f'"{a}"' for a in args)
        print(("[dry run] " if self.dry_run else "> ") + shown + (" < (secret data)" if stdin else ""))
        if self.dry_run:
            return ""
        result = subprocess.run(self._command(args), input=stdin, cwd=cwd, env=env, check=True,
                                stdout=subprocess.PIPE if capture else None)
        return result.stdout.decode().strip() if capture else ""

    def exists(self, args):
        """Whether a describe/get command succeeds. In a dry run nothing exists, so every create is shown."""
        if self.dry_run:
            return False
        return subprocess.run(self._command(args), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def find_gcloud():
    found = os.environ.get("GCLOUD") or shutil.which("gcloud.cmd") or shutil.which("gcloud")
    if not found:
        default = os.path.expandvars(r"%LOCALAPPDATA%\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd")
        found = default if os.path.exists(default) else "gcloud"
    return found


def write_temp_json(data):
    handle, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def setup(c, r):
    p = ["--project", c.project]
    r.run(["gcloud", "services", "enable", *APIS, *p])

    # service accounts: the API runs as one; Cloud Tasks and Cloud Scheduler sign their calls as the other
    for name, title in (("bpm-api", "Band PDF Manager API"), ("bpm-tasks", "Band PDF Manager tasks")):
        if not r.exists(["gcloud", "iam", "service-accounts", "describe", f"{name}@{c.project}.iam.gserviceaccount.com", *p]):
            r.run(["gcloud", "iam", "service-accounts", "create", name, "--display-name", title, *p])
    api_member = f"serviceAccount:{c.api_account}"
    for role in ("roles/datastore.user", "roles/cloudtasks.enqueuer", "roles/monitoring.metricWriter"):
        r.run(["gcloud", "projects", "add-iam-policy-binding", c.project, "--member", api_member, "--role", role,
               "--condition=None", "--quiet"])
    # the API signs upload URLs as itself, and creates tasks that carry the invoker's token
    r.run(["gcloud", "iam", "service-accounts", "add-iam-policy-binding", c.api_account, "--member", api_member,
           "--role", "roles/iam.serviceAccountTokenCreator", *p])
    r.run(["gcloud", "iam", "service-accounts", "add-iam-policy-binding", c.invoker_account, "--member", api_member,
           "--role", "roles/iam.serviceAccountUser", *p])

    # Firestore and the indexes the job queries need (firestore.indexes.json)
    if not r.exists(["gcloud", "firestore", "databases", "describe", "--database=(default)", *p]):
        r.run(["gcloud", "firestore", "databases", "create", f"--location={c.region}", "--type=firestore-native", *p])
    with open(os.path.join(ROOT, "firestore.indexes.json"), encoding="utf-8") as f:
        indexes = json.load(f)["indexes"]
    for index in indexes:
        fields = [f"--field-config=field-path={x['fieldPath']},order={x['order'].lower()}" for x in index["fields"]]
        args = ["gcloud", "firestore", "indexes", "composite", "create",
                f"--collection-group={index['collectionGroup']}", *fields, "--async", *p]
        try:
            r.run(args)
        except subprocess.CalledProcessError:
            print("  (already there)")

    # the bucket for job files: private, deletes old work, takes uploads from the site
    bucket = f"gs://{c.bucket}"
    if not r.exists(["gcloud", "storage", "buckets", "describe", bucket, *p]):
        r.run(["gcloud", "storage", "buckets", "create", bucket, f"--location={c.region}",
               "--uniform-bucket-level-access", "--public-access-prevention", *p])
    lifecycle = write_temp_json({"rule": [{"action": {"type": "Delete"},
                                           "condition": {"age": LIFECYCLE_DAYS, "matchesPrefix": ["work/"]}}]})
    cors = write_temp_json([{"origin": c.site_origins, "method": ["PUT"], "responseHeader": ["Content-Type"],
                             "maxAgeSeconds": 3600}])
    try:
        r.run(["gcloud", "storage", "buckets", "update", bucket, f"--lifecycle-file={lifecycle}",
               f"--cors-file={cors}", *p])
    finally:
        os.remove(lifecycle)
        os.remove(cors)
    r.run(["gcloud", "storage", "buckets", "add-iam-policy-binding", bucket, "--member", api_member,
           "--role", "roles/storage.objectAdmin", *p])

    # secrets: the Google OAuth client from this machine, and a new token key made here (never this
    # machine's: production gets its own, and Drive is connected again there)
    client_file = os.path.join(ROOT, "band_pdf_manager", "src", "endpoints", "secrets", "google_web_client.json")
    def client_data():
        with open(client_file, "rb") as f:
            return f.read()

    def new_key():
        from cryptography.fernet import Fernet
        return Fernet.generate_key()

    secrets = [(c.client_secret, client_data), (c.key_secret, new_key)]
    for name, data in secrets:
        if not r.exists(["gcloud", "secrets", "describe", name, *p]):
            r.run(["gcloud", "secrets", "create", name, "--replication-policy=user-managed",
                   f"--locations={c.region}", "--data-file=-", *p], stdin=None if r.dry_run else data())
        r.run(["gcloud", "secrets", "add-iam-policy-binding", name, "--member", api_member,
               "--role", "roles/secretmanager.secretAccessor", *p])

    # where the API image is kept; only the newest two are kept
    if not r.exists(["gcloud", "artifacts", "repositories", "describe", c.repository, f"--location={c.region}", *p]):
        r.run(["gcloud", "artifacts", "repositories", "create", c.repository, "--repository-format=docker",
               f"--location={c.region}", *p])
    policy = write_temp_json([{"name": "keep-newest-2", "action": {"type": "Keep"},
                               "mostRecentVersions": {"keepCount": 2}},
                              {"name": "delete-the-rest", "action": {"type": "Delete"},
                               "condition": {"tagState": "any"}}])
    try:
        r.run(["gcloud", "artifacts", "repositories", "set-cleanup-policies", c.repository,
               f"--location={c.region}", f"--policy={policy}", "--no-dry-run", *p])
    finally:
        os.remove(policy)

    # the task queue: at most 2 tries a task, 2 at a time
    queue_args = [c.queue, f"--location={c.region}", "--max-attempts=2", "--max-concurrent-dispatches=2", *p]
    if r.exists(["gcloud", "tasks", "queues", "describe", c.queue, f"--location={c.region}", *p]):
        r.run(["gcloud", "tasks", "queues", "update", *queue_args])
    else:
        r.run(["gcloud", "tasks", "queues", "create", *queue_args])


def git_tag():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, check=True,
                              stdout=subprocess.PIPE).stdout.decode().strip()
    except (OSError, subprocess.CalledProcessError):
        return "latest"


def read_allow_list(c, r):
    """The addresses on the allow list, or None when there is no list yet."""
    p = ["--project", c.project]
    if not r.exists(["gcloud", "secrets", "describe", c.allow_secret, *p]):
        return None
    text = r.run(["gcloud", "secrets", "versions", "access", "latest", f"--secret={c.allow_secret}", *p], capture=True)
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def allow(c, r, add=(), remove=()):
    """Shows the allow list, or saves it with the addresses in add and without those in remove."""
    p = ["--project", c.project]
    current = read_allow_list(c, r)
    if not add and not remove:
        if current is None:
            print("No allow list yet. Add the first address with: deploy.py allow --add you@example.com")
        else:
            print("\n".join(current) if current else "The allow list is empty: nobody can use the app.")
        return current
    emails = list(current or [])
    for email in add:
        if "@" not in email:
            raise SystemExit(f"{email!r} isn't an email address")
        if email.lower() not in (e.lower() for e in emails):
            emails.append(email)
    emails = [e for e in emails if e.lower() not in (x.lower() for x in remove)]
    data = ("# who may use Band PDF Manager; change it with deploy.py allow\n" + "".join(f"{e}\n" for e in emails)).encode()
    if current is None:
        r.run(["gcloud", "secrets", "create", c.allow_secret, "--replication-policy=user-managed",
               f"--locations={c.region}", "--data-file=-", *p], stdin=data)
        r.run(["gcloud", "secrets", "add-iam-policy-binding", c.allow_secret, "--member",
               f"serviceAccount:{c.api_account}", "--role", "roles/secretmanager.secretAccessor", *p])
    else:
        r.run(["gcloud", "secrets", "versions", "add", c.allow_secret, "--data-file=-", *p], stdin=data)
    print(f"The allow list now has {len(emails)} address{'es' if len(emails) != 1 else ''}.")
    return emails


def deploy(c, r, tag=None):
    p = ["--project", c.project]
    # the API refuses everyone when its list is missing, so make sure there is one first
    if not r.dry_run and not r.exists(["gcloud", "secrets", "describe", c.allow_secret, *p]):
        raise SystemExit("There's no allow list yet, so nobody could use the app. "
                         "Make one first: deploy.py allow --add you@example.com")
    image = c.image(tag or git_tag())
    r.run(["gcloud", "auth", "configure-docker", f"{c.region}-docker.pkg.dev", "--quiet"])
    r.run(["docker", "build", "-t", image, "."], cwd=ROOT)
    r.run(["docker", "push", image])

    # a redeploy keeps the service's URL, which the tasks need from the first request
    url = None
    if r.exists(["gcloud", "run", "services", "describe", c.service, f"--region={c.region}", *p]):
        url = r.run(["gcloud", "run", "services", "describe", c.service, f"--region={c.region}",
                     "--format=value(status.url)", *p], capture=True)
    # the settings go in a file: gcloud.cmd runs through cmd.exe, which would split them at | or ^
    env_file = write_temp_json(c.env_vars(url))
    service_args = [
        c.service, f"--image={image}", f"--region={c.region}", f"--service-account={c.api_account}",
        "--allow-unauthenticated",  # the browser calls it; the app checks Auth0 logins and task tokens itself
        "--cpu=1", "--memory=1Gi", "--concurrency=8", "--timeout=1800", "--min-instances=0", "--max-instances=2",
        f"--set-secrets=/var/bpm/key/token_enc.key={c.key_secret}:latest,"
        f"/var/bpm/client/google_web_client.json={c.client_secret}:latest,"
        f"{ALLOWED_USERS_FILE}={c.allow_secret}:latest",
        f"--env-vars-file={env_file}", *p]
    try:
        r.run(["gcloud", "run", "deploy", *service_args])
    finally:
        os.remove(env_file)
    url = url or r.run(["gcloud", "run", "services", "describe", c.service, f"--region={c.region}",
                 "--format=value(status.url)", *p], capture=True) or f"https://{c.service}-PROJECT-NUMBER.{c.region}.run.app"
    # the service's own URL is only known once it exists: tasks call it, and tokens are made for it
    r.run(["gcloud", "run", "services", "update", c.service, f"--region={c.region}",
           f"--update-env-vars=BPM_SERVICE_URL={url}", *p])
    r.run(["gcloud", "run", "services", "add-iam-policy-binding", c.service, f"--region={c.region}",
           "--member", f"serviceAccount:{c.invoker_account}", "--role", "roles/run.invoker", *p])

    job_args = [c.scheduler_job, f"--location={c.region}", "--schedule=0 * * * *", f"--uri={url}/internal/cleanup",
                "--http-method=POST", f"--oidc-service-account-email={c.invoker_account}",
                f"--oidc-token-audience={url}", *p]
    if r.exists(["gcloud", "scheduler", "jobs", "describe", c.scheduler_job, f"--location={c.region}", *p]):
        r.run(["gcloud", "scheduler", "jobs", "update", "http", *job_args])
    else:
        r.run(["gcloud", "scheduler", "jobs", "create", "http", *job_args])

    site(c, r, url)
    return url


def site(c, r, url=None):
    """Builds the frontend to call the API at url (by default the deployed service's) and publishes it."""
    if not url:
        url = r.run(["gcloud", "run", "services", "describe", c.service, f"--region={c.region}",
                     "--format=value(status.url)", "--project", c.project], capture=True) \
            or f"https://{c.service}-PROJECT-NUMBER.{c.region}.run.app"
    env = {**os.environ, "VITE_API_BASE": url}
    r.run(["npm", "--prefix", "band_pdf_manager", "run", "build"], cwd=ROOT, env=env)
    r.run(["npx", "--yes", "firebase-tools", "deploy", "--only", "hosting", "--project", c.project], cwd=ROOT)
    print(f"\nAPI: {url}\nSite: {c.site_origins[0]}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("what", choices=["setup", "deploy", "site", "all", "allow"],
                        help="site: only build and publish the frontend, for the API already deployed; "
                             "allow: show or change who may use the app")
    parser.add_argument("--add", nargs="+", default=[], metavar="EMAIL", help="allow: addresses to let in")
    parser.add_argument("--remove", nargs="+", default=[], metavar="EMAIL", help="allow: addresses to take off")
    parser.add_argument("--project", default="band-pdf-manager")
    parser.add_argument("--region", default="us-east1")
    parser.add_argument("--test-mode", action="store_true", help="read only the recorded test scores (no Vision quota)")
    parser.add_argument("--dry-run", action="store_true", help="print the commands without running them")
    parser.add_argument("--tag", help="the image tag (default: the git commit)")
    args = parser.parse_args(argv)
    c = Config(args.project, args.region, test_mode=args.test_mode)
    r = Runner(dry_run=args.dry_run)
    if args.what in ("setup", "all"):
        setup(c, r)
    if args.what in ("deploy", "all"):
        deploy(c, r, args.tag)
    if args.what == "site":
        site(c, r)
    if args.what == "allow":
        allow(c, r, args.add, args.remove)
    return r


if __name__ == "__main__":
    main()
    sys.exit(0)
