#!/usr/bin/env python3
"""Install/reload or uninstall silent daemon, web, and watcher LaunchAgents."""

import argparse
import os
import plistlib
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SERVICES = {
    "com.maximus.assistant": "start_background.sh",
    "com.maximus.web": "start_web.sh",
    "com.maximus.dev-watch": "start_watch.sh",
}


def service_config(label: str, wrapper: str) -> dict:
    return {
        "Label": label,
        "ProgramArguments": [str(ROOT / "scripts" / wrapper)],
        "WorkingDirectory": str(ROOT),
        "LimitLoadToSessionType": "Aqua",
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 3,
        "EnvironmentVariables": {
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "MAXIMUS_DAEMON": "1", "MAXIMUS_SILENT": "1", "MAXIMUS_TTS": "0", "MAXIMUS_DUCK": "0",
        },
        # Python RotatingFileHandler owns each log. launchd must not keep a second
        # descriptor on that same file, which would bypass rollover after a rename.
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--generate-only", action="store_true", help="Write reviewable project-local plist copies")
    args = parser.parse_args()
    domain = f"gui/{os.getuid()}"
    target = Path.home() / "Library" / "LaunchAgents"
    generated = ROOT / "config" / "launchagents"
    if not args.uninstall:
        if not (ROOT / ".venv" / "bin" / "python3").exists():
            parser.error("Create the project .venv and install requirements-web.txt first.")
        generated.mkdir(parents=True, exist_ok=True)
        (ROOT / "logs").mkdir(exist_ok=True)
        for label, wrapper in SERVICES.items():
            path = ROOT / "scripts" / wrapper
            path.chmod(path.stat().st_mode | 0o111)
            (generated / f"{label}.plist").write_bytes(plistlib.dumps(service_config(label, wrapper)))
        if args.generate_only:
            print(f"Generated LaunchAgents in {generated}")
            return
        target.mkdir(parents=True, exist_ok=True)
    # Stop the watcher first so installation cannot race a source-triggered restart.
    for label in reversed(SERVICES):
        subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{label}"], capture_output=True, check=False)
    for label in SERVICES:
        destination = target / f"{label}.plist"
        if args.uninstall:
            destination.unlink(missing_ok=True)
            print(f"Uninstalled {label}")
            continue
        staging = destination.with_suffix(".plist.tmp")
        staging.write_bytes((generated / f"{label}.plist").read_bytes())
        staging.replace(destination)
        subprocess.run(["/bin/launchctl", "enable", f"{domain}/{label}"], check=True)
        subprocess.run(["/bin/launchctl", "bootstrap", domain, str(destination)], check=True)
        subprocess.run(["/bin/launchctl", "kickstart", "-k", f"{domain}/{label}"], check=True)
        print(f"Started {label} (silent)")


if __name__ == "__main__":
    main()
