"""Loads config/development.env for the local development server (see that file)."""
import os

DEV_ENV = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "config",
                                        "development.env"))


def load(path=DEV_ENV):
    """Set each NAME=value in the file that is not already set in the environment. Returns what it set."""
    loaded = {}
    if not os.path.exists(path):
        return loaded
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = (part.strip() for part in line.split("=", 1))
            if name and name not in os.environ:
                os.environ[name] = value.strip('"').strip("'")
                loaded[name] = os.environ[name]
    return loaded
