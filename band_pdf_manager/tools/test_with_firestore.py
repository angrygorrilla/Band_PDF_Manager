"""Run the backend tests against the Firestore emulator (BPM_STORE=firestore), then stop it.

The emulator runs in Docker by default, from Google's image
gcr.io/google.com/cloudsdktool/google-cloud-cli:emulators, so it needs Docker Desktop running and nothing
else. With BPM_EMULATOR=gcloud it runs from the Google Cloud CLI instead, which needs
`gcloud components install cloud-firestore-emulator` and Java 25 or newer on the PATH.
Run from the repository root:

    .venv\\Scripts\\python band_pdf_manager\\tools\\test_with_firestore.py

Any arguments are passed to unittest, eg. a test name. Nothing reaches a real Google Cloud project: the
emulator's project is a demo- one.
"""
import os
import shutil
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.normpath(os.path.join(HERE, "..", "tests"))
HOST, PORT = "127.0.0.1", 8086
PROJECT = "demo-band-pdf-manager"
IMAGE = "gcr.io/google.com/cloudsdktool/google-cloud-cli:emulators"
CONTAINER = "bpm-firestore-emulator"


def gcloud():
    found = os.environ.get("GCLOUD") or shutil.which("gcloud.cmd") or shutil.which("gcloud")
    if not found:
        default = os.path.expandvars(r"%LOCALAPPDATA%\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd")
        found = default if os.path.exists(default) else None
    if not found:
        raise SystemExit("gcloud not found: install the Google Cloud CLI, or set GCLOUD to its path")
    return found


def wait_for_port(seconds=120):
    """Until the emulator answers (with Docker the port opens before the emulator inside is ready)."""
    import requests

    deadline = time.time() + seconds
    while time.time() < deadline:
        with socket.socket() as s:
            port_open = s.connect_ex((HOST, PORT)) == 0
        if port_open:
            try:
                if requests.get(f"http://{HOST}:{PORT}/", timeout=2).ok:
                    return
            except requests.RequestException:
                pass
        time.sleep(0.5)
    raise SystemExit(f"the Firestore emulator did not start on {HOST}:{PORT}")


def start():
    if os.environ.get("BPM_EMULATOR", "docker") == "gcloud":
        return subprocess.Popen(
            [gcloud(), "emulators", "firestore", "start", f"--host-port={HOST}:{PORT}", f"--project={PROJECT}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    return subprocess.Popen(
        ["docker", "run", "--rm", "--name", CONTAINER, "-p", f"{HOST}:{PORT}:{PORT}", IMAGE,
         "gcloud", "emulators", "firestore", "start", f"--host-port=0.0.0.0:{PORT}", f"--project={PROJECT}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop(process):
    if os.environ.get("BPM_EMULATOR", "docker") != "gcloud":
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    if os.name == "nt":  # gcloud starts Java in a child process: stop the whole tree
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        process.terminate()
    process.wait(30)


def main(argv):
    emulator = start()
    try:
        wait_for_port()
        env = {**os.environ, "BPM_STORE": "firestore", "FIRESTORE_EMULATOR_HOST": f"{HOST}:{PORT}",
               "BPM_GCP_PROJECT": PROJECT}
        command = [sys.executable, "-m", "unittest"] + (argv or ["discover", "-s", TESTS])
        return subprocess.run(command, env=env, cwd=os.path.join(TESTS, "..")).returncode
    finally:
        stop(emulator)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
