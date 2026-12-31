"""Deploy Band PDF Manager to Google Cloud (plan step G5 in GCP_SERVERLESS_PLAN.md).

Two parts, both safe to run again:

    setup   once, and after changing it: turns on the APIs, makes the service accounts and their roles,
            Firestore and its indexes, the bucket (lifecycle rule, CORS), the secrets, the Artifact
            Registry repository and the Cloud Tasks queue
    deploy  each release: builds and pushes the API image, deploys it to Cloud Run, points the cleanup
            schedule at it, then builds the frontend and deploys it to Firebase Hosting
    setup-ci  once: lets GitHub Actions deploy (.github/workflows/ci.yml) without a stored key. It makes a
            deployer service account and a Workload Identity pool that trusts only this repository's branch
            for the environment, then prints the values the workflow needs
    secrets  once, after Terraform: puts the values in the secrets it made (dev and test only)
    picker-key  once: makes the API key Google's file picker needs, for "Add existing score from Drive".
            The next deploy finds it and builds it into the site; until then the button is not shown

Run from the repository root, with the Google Cloud CLI logged in as a project owner, Docker Desktop
running, and the Firebase CLI available through npx:

    .venv\\Scripts\\python deploy\\deploy.py setup --dry-run     # print the commands, run nothing
    .venv\\Scripts\\python deploy\\deploy.py setup
    .venv\\Scripts\\python deploy\\deploy.py deploy

There are three environments (settings.json), each in a Google Cloud project of its own, so their data can't mix.
Every command is for the live app unless it says --env dev or --env test. Those two are set up by Terraform
(infra/) instead of setup, setup-ci and picker-key: "The dev and test sites" in README.md has the steps.

--test-mode deploys the API with BPM_VISION_MODE=recorded, so it reads only the recorded test scores and
uses no Vision quota. Some steps cannot be scripted (Google login in Firebase, the OAuth client, Firebase on the
project, the budget): see "Before the first deploy" in SERVERLESS_PROGRESS.md.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
# what this script and Terraform (infra/) both need to know: the environments, APIs and roles
with open(os.path.join(ROOT, "deploy", "settings.json"), encoding="utf-8") as _f:
    SETTINGS = json.load(_f)
ENVIRONMENTS = SETTINGS["environments"]
APIS = SETTINGS["apis"]
LIFECYCLE_DAYS = SETTINGS["work_files_days"]  # anything under work/ older than this is deleted, whatever the app did
SECRETS_DIR = os.path.join(ROOT, "band_pdf_manager", "src", "endpoints", "secrets")


class Config:
    def __init__(self, project, region=SETTINGS["region"], service="api", test_mode=False):
        self.project, self.region, self.service = project, region, service
        # which of ENVIRONMENTS this is, or None for a project of someone's own
        self.environment = next((name for name, e in ENVIRONMENTS.items() if e["project"] == project), None)
        settings = ENVIRONMENTS.get(self.environment, {})
        self.branch = settings.get("branch", "main")
        self.vision_mode = "recorded" if test_mode else settings.get("vision_mode", "live")
        self.monthly_pages = settings.get("monthly_pages")
        self.terraform = settings.get("terraform", False)  # whether infra/ sets the project up, instead of setup()
        # the OAuth client downloaded from the project. The plain name is the one this machine's API uses
        name = f"google_web_client.{self.environment}.json" if self.terraform else "google_web_client.json"
        self.client_file = os.path.join(SECRETS_DIR, name)
        self.bucket = f"{project}-jobs"
        self.queue = "bpm-tasks"
        self.repository = "bpm"
        self.api_account = f"bpm-api@{project}.iam.gserviceaccount.com"
        self.invoker_account = f"bpm-tasks@{project}.iam.gserviceaccount.com"
        self.client_secret = "bpm-google-client"
        self.key_secret = "bpm-token-key"
        self.scheduler_job = "bpm-cleanup"
        self.site_origins = [f"https://{project}.web.app", f"https://{project}.firebaseapp.com"]
        self.picker_key = "bpm-picker"
        self.deployer_account = f"bpm-deployer@{project}.iam.gserviceaccount.com"
        self.github_repository = SETTINGS["repository"]
        self.identity_pool = "github"
        self.identity_provider = "github"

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
            "BPM_VISION_MODE": self.vision_mode,
            "FRONTEND_ORIGINS": ",".join(self.site_origins),
            "TOKEN_KEY_PATH": "/var/bpm/key/token_enc.key",
            "GOOGLE_CLIENT_SECRETS": "/var/bpm/client/google_web_client.json",
            # the first users and admins (after that, the app's Users page is what counts): from this machine's
            # environment (in CI, GitHub secrets), since the repository is public
            "BPM_ALLOWED_EMAILS": os.environ.get("BPM_ALLOWED_EMAILS", ""),
            "BPM_ADMIN_EMAILS": os.environ.get("BPM_ADMIN_EMAILS", ""),
        }
        if self.monthly_pages:
            values["BPM_VISION_MONTHLY_PAGES"] = str(self.monthly_pages)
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


def client_data(c):
    """The OAuth client file for this project. Stops if it is missing or is another environment's, because the
    site would then connect people's Drive through the wrong project."""
    if not os.path.isfile(c.client_file):
        sys.exit(f"Nothing was set up: download the OAuth client of {c.project} and save it as {c.client_file}")
    with open(c.client_file, "rb") as f:
        data = f.read()
    owner = json.loads(data).get("web", {}).get("project_id")
    if c.environment and owner != c.project:
        sys.exit(f"Nothing was set up: {c.client_file} is from the project {owner}, not {c.project}.")
    return data


def new_key():
    from cryptography.fernet import Fernet
    return Fernet.generate_key()


def secrets(c, r):
    """Puts the values in the secrets Terraform made places for. A secret that has a value already keeps it."""
    p = ["--project", c.project]
    missing = [name for name in (c.client_secret, c.key_secret)
               if not r.exists(["gcloud", "secrets", "versions", "describe", "latest", f"--secret={name}", *p])]
    values = {}
    if not r.dry_run:  # both are ready before either is stored
        if c.client_secret in missing:
            values[c.client_secret] = client_data(c)
        values[c.key_secret] = new_key()
    for name in missing:
        r.run(["gcloud", "secrets", "versions", "add", name, "--data-file=-", *p], stdin=values.get(name))
    if not missing:
        print("Both secrets have a value already.")


def setup(c, r):
    p = ["--project", c.project]
    if not r.dry_run and not r.exists(["gcloud", "secrets", "describe", c.client_secret, *p]):
        client_data(c)  # needed further down: better to stop now than half way
    r.run(["gcloud", "services", "enable", *APIS, *p])

    # service accounts: the API runs as one; Cloud Tasks and Cloud Scheduler sign their calls as the other
    for name, title in (("bpm-api", "Band PDF Manager API"), ("bpm-tasks", "Band PDF Manager tasks")):
        if not r.exists(["gcloud", "iam", "service-accounts", "describe", f"{name}@{c.project}.iam.gserviceaccount.com", *p]):
            r.run(["gcloud", "iam", "service-accounts", "create", name, "--display-name", title, *p])
    api_member = f"serviceAccount:{c.api_account}"
    for role in SETTINGS["api_roles"]:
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
    for name, data in ((c.client_secret, lambda: client_data(c)), (c.key_secret, new_key)):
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


# what `deploy` does, and so what the GitHub deployer may do: run.admin deploys the service and lets the
# tasks account call it; the image goes to Artifact Registry; the cleanup job is updated; the site is
# published (Firebase also reads the project's API keys); the service runs as bpm-api, and the cleanup job
# signs as bpm-tasks, so the deployer must be able to act as both
DEPLOYER_ROLES = SETTINGS["deployer_roles"]


def provider_trust(c):
    """Which GitHub sign-ins Google Cloud accepts: only workflow runs on this repository's branch for c."""
    return {
        "--attribute-mapping": "google.subject=assertion.sub,attribute.repository=assertion.repository,"
                               "attribute.ref=assertion.ref",
        "--attribute-condition": f"assertion.repository == '{c.github_repository}' && "
                                 f"assertion.ref == 'refs/heads/{c.branch}'",
    }


def setup_ci(c, r):
    p = ["--project", c.project]
    number = r.run(["gcloud", "projects", "describe", c.project, "--format=value(projectNumber)"],
                   capture=True) or "PROJECT-NUMBER"

    name = c.deployer_account.split("@")[0]
    if not r.exists(["gcloud", "iam", "service-accounts", "describe", c.deployer_account, *p]):
        r.run(["gcloud", "iam", "service-accounts", "create", name, "--display-name",
               "Band PDF Manager deployer (GitHub Actions)", *p])
    member = f"serviceAccount:{c.deployer_account}"
    for role in DEPLOYER_ROLES:
        r.run(["gcloud", "projects", "add-iam-policy-binding", c.project, "--member", member, "--role", role,
               "--condition=None", "--quiet"])
    for account in (c.api_account, c.invoker_account):
        r.run(["gcloud", "iam", "service-accounts", "add-iam-policy-binding", account, "--member", member,
               "--role", "roles/iam.serviceAccountUser", *p])

    # GitHub's sign-in tokens are trusted only from this repository's branch for this environment
    where = ["--location=global", *p]
    if not r.exists(["gcloud", "iam", "workload-identity-pools", "describe", c.identity_pool, *where]):
        r.run(["gcloud", "iam", "workload-identity-pools", "create", c.identity_pool,
               "--display-name=GitHub Actions", *where])
    # in a flags file: the condition's && would end the command in cmd.exe, which runs gcloud.cmd
    trust = write_temp_json(provider_trust(c))
    provider_args = [c.identity_provider, f"--workload-identity-pool={c.identity_pool}",
                     f"--flags-file={trust}", *where]
    try:
        if r.exists(["gcloud", "iam", "workload-identity-pools", "providers", "describe", c.identity_provider,
                     f"--workload-identity-pool={c.identity_pool}", *where]):
            r.run(["gcloud", "iam", "workload-identity-pools", "providers", "update-oidc", *provider_args])
        else:
            r.run(["gcloud", "iam", "workload-identity-pools", "providers", "create-oidc", *provider_args,
                   "--issuer-uri=https://token.actions.githubusercontent.com"])
    finally:
        os.remove(trust)
    pool = f"projects/{number}/locations/global/workloadIdentityPools/{c.identity_pool}"
    r.run(["gcloud", "iam", "service-accounts", "add-iam-policy-binding", c.deployer_account,
           "--member", f"principalSet://iam.googleapis.com/{pool}/attribute.repository/{c.github_repository}",
           "--role", "roles/iam.workloadIdentityUser", *p])

    provider = f"{pool}/providers/{c.identity_provider}"
    print(f"\nIn .github/workflows/ci.yml:\n  workload_identity_provider: {provider}\n"
          f"  service_account: {c.deployer_account}")
    return provider


def picker_key(c, r):
    """The API key for Google's file picker. The site sends it to every visitor, so it is no secret: what protects
    it is that it works only from the site (or a developer's own machine), and only for the picker."""
    p = ["--project", c.project]
    r.run(["gcloud", "services", "enable", "picker.googleapis.com", "apikeys.googleapis.com", *p])
    # Google shows the picker in a frame from docs.google.com, which uses the key too
    sites = [*c.site_origins, "http://localhost:5173", "http://127.0.0.1:5173", "https://docs.google.com"]
    if not r.exists(["gcloud", "services", "api-keys", "describe", c.picker_key, "--quiet", *p]):
        r.run(["gcloud", "services", "api-keys", "create", f"--key-id={c.picker_key}",
               "--display-name=Band PDF Manager file picker",
               "--allowed-referrers=" + ",".join(f"{s}/*" for s in sites),
               "--api-target=service=picker.googleapis.com", *p])
    key = find_picker_key(c, r) or "THE-KEY"
    print(f"\nThe next deploy builds the key into the site. To use it on this machine, add to "
          f"band_pdf_manager/.env.local:\n  VITE_GOOGLE_API_KEY={key}")


def find_picker_key(c, r):
    """The picker's API key, or None if picker_key was never run."""
    p = ["--project", c.project]
    if not r.exists(["gcloud", "services", "api-keys", "describe", c.picker_key, "--quiet", *p]):
        return None
    try:
        return r.run(["gcloud", "services", "api-keys", "get-key-string", c.picker_key, "--format=value(keyString)", *p],
                     capture=True) or None
    except subprocess.CalledProcessError:
        return None  # not worth failing a deploy for: the site works without it


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE).stdout.decode().strip()


def check_source(c, r):
    """Only what is committed on main may go to the live app. Anything may go to the others."""
    if c.environment != "live":
        return
    branch = os.environ.get("GITHUB_REF_NAME") or git("rev-parse", "--abbrev-ref", "HEAD")
    problem = None
    if branch != c.branch:
        problem = f"the live app is deployed only from {c.branch}, and this is {branch}."
    elif git("status", "--porcelain", "--untracked-files=no"):
        problem = "there are changes that aren't committed."
    if problem and not r.dry_run:
        sys.exit(f"Nothing was deployed: {problem} To try it out, deploy it with --env dev or --env test.")
    if problem:
        print(f"Note: a real deploy would stop here: {problem}")


def git_tag():
    try:
        return git("rev-parse", "--short", "HEAD")
    except (OSError, subprocess.CalledProcessError):
        return "latest"


def check_login_settings(c, r, *names):
    """Stops before anything is deployed if people could not log in to the result, or connect Drive. What is
    deployed already is left as it is."""
    names = ["VITE_FIREBASE_API_KEY", *names]
    if c.environment != "live":
        names.append("VITE_GOOGLE_CLIENT_ID")  # .env.production holds the live one, which must not be used here
    missing = [name for name in names if not os.environ.get(name, "").strip()]
    if not missing:
        return
    message = f"{' and '.join(missing)} must be set, or nobody could log in or connect Drive. See \"Deploying\" in README.md."
    if not r.dry_run:
        sys.exit(f"Nothing was deployed: {message}")
    print(f"Note: a real deploy would stop here. {message}")


def deploy(c, r, tag=None):
    check_source(c, r)
    check_login_settings(c, r, "BPM_ADMIN_EMAILS")
    p = ["--project", c.project]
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
        "--allow-unauthenticated",  # the browser calls it; the app checks logins and task tokens itself
        "--cpu=1", "--memory=1Gi", "--concurrency=8", "--timeout=1800", "--min-instances=0", "--max-instances=2",
        f"--set-secrets=/var/bpm/key/token_enc.key={c.key_secret}:latest,"
        f"/var/bpm/client/google_web_client.json={c.client_secret}:latest",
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
        check_source(c, r)
        check_login_settings(c, r)
        url = r.run(["gcloud", "run", "services", "describe", c.service, f"--region={c.region}",
                     "--format=value(status.url)", "--project", c.project], capture=True) \
            or f"https://{c.service}-PROJECT-NUMBER.{c.region}.run.app"
    env = {**os.environ, "VITE_API_BASE": url, "VITE_FIREBASE_PROJECT": c.project}
    if c.environment and c.environment != "live":
        env["VITE_ENVIRONMENT"] = c.environment  # the site says so at the top of every page
    key = find_picker_key(c, r)
    if key:
        env["VITE_GOOGLE_API_KEY"] = key
    else:
        print("Note: there is no API key for Google's file picker, so the site will not offer to add scores already "
              "in Drive. `deploy.py picker-key` makes one.")
    r.run(["npm", "--prefix", "band_pdf_manager", "run", "build"], cwd=ROOT, env=env)
    r.run(["npx", "--yes", "firebase-tools", "deploy", "--only", "hosting", "--project", c.project], cwd=ROOT)
    print(f"\nAPI: {url}\nSite: {c.site_origins[0]}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("what", choices=["setup", "deploy", "site", "all", "setup-ci", "picker-key", "secrets"],
                        help="site: only build and publish the frontend, for the API already deployed")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--env", choices=list(ENVIRONMENTS), default="live", help="which of our own (default: live)")
    where.add_argument("--project", help="another Google Cloud project instead")
    parser.add_argument("--region", default=SETTINGS["region"])
    parser.add_argument("--test-mode", action="store_true", help="read only the recorded test scores (no Vision quota)")
    parser.add_argument("--dry-run", action="store_true", help="print the commands without running them")
    parser.add_argument("--tag", help="the image tag (default: the git commit)")
    args = parser.parse_args(argv)
    c = Config(args.project or ENVIRONMENTS[args.env]["project"], args.region, test_mode=args.test_mode)
    if c.terraform and args.what in ("setup", "all", "setup-ci", "picker-key"):
        parser.error(f"Terraform sets up {c.environment}: see infra/envs/{c.environment}, and \"The dev and test sites\" "
                     "in README.md.")
    r = Runner(dry_run=args.dry_run)
    if args.what == "secrets":
        secrets(c, r)
    if args.what in ("setup", "all"):
        setup(c, r)
    if args.what in ("deploy", "all"):
        deploy(c, r, args.tag)
    if args.what == "site":
        site(c, r)
    if args.what == "picker-key":
        picker_key(c, r)
    if args.what == "setup-ci":
        setup_ci(c, r)
    return r


if __name__ == "__main__":
    main()
    sys.exit(0)
