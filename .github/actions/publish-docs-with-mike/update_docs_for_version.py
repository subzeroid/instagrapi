"""Publish an immutable release's docs and keep latest on the newest version."""

import json
import subprocess
import sys

from packaging.version import Version


def publish(version):
    release = Version(version)
    versions = json.loads(subprocess.check_output(["mike", "list", "--json"], text=True))
    latest = next((entry["version"] for entry in versions if "latest" in entry["aliases"]), None)

    if latest == version:
        return
    if latest and release < Version(latest):
        if not any(entry["version"] == version for entry in versions):
            subprocess.run(["mike", "deploy", version], check=True)
        return
    if latest:
        subprocess.run(["mike", "retitle", latest, latest], check=True)
    subprocess.run(
        ["mike", "deploy", "--update-aliases", "--title", f"{version} (latest)", version, "latest"], check=True
    )


if __name__ == "__main__":
    publish(sys.argv[1])
