"""Bounded, silent launchd lifecycle operations for the native desktop client.

The menu bar owns these operations, not the assistant's context. Hiding a window
does nothing here; only an explicit complete quit unloads the Maximus jobs.
"""

import os
import plistlib
from utils import processes as subprocess
import threading
import time
from pathlib import Path
from xml.parsers.expat import ExpatError


SERVICES = {
    "com.maximus.assistant": "start_background.sh",
    "com.maximus.web": "start_web.sh",
}
LAUNCHCTL = "/bin/launchctl"
COMMAND_TIMEOUT = 10
ABSENT_SERVICE = 113


class DesktopServices:
    """Manage the existing user jobs without rewriting plists or using a shell."""

    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()
        self.domain = f"gui/{os.getuid()}"
        self.launch_agents = Path.home() / "Library" / "LaunchAgents"
        self._lock = threading.RLock()

    def _run(self, *arguments: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                [LAUNCHCTL, *arguments], capture_output=True, text=True,
                timeout=COMMAND_TIMEOUT, check=False,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                f"Maximus service operation timed out after {COMMAND_TIMEOUT} seconds."
            ) from None
        except OSError:
            raise RuntimeError("The macOS service manager is unavailable.") from None

    def _loaded(self, label: str) -> bool:
        result = self._run("print", f"{self.domain}/{label}")
        if result.returncode == 0:
            return True
        if result.returncode == ABSENT_SERVICE:
            return False
        # launchctl output can contain environment/private paths. Report the
        # actionable service and exit code without displaying its raw output.
        raise RuntimeError(
            f"Could not check {label} (launchctl exit {result.returncode})."
        )

    def _validate_plist(self, label: str) -> Path:
        path = self.launch_agents / f"{label}.plist"
        expected_script = self.root / "scripts" / SERVICES[label]
        try:
            with path.open("rb") as stream:
                # These installed configurations are small. Reject unrelated or
                # malformed inputs without loading an unbounded file in the UI.
                content = stream.read(1_048_577)
            if len(content) > 1_048_576:
                raise ValueError("Configuration is too large")
            config = plistlib.loads(content)
        except (OSError, ValueError, TypeError, plistlib.InvalidFileException, ExpatError):
            raise RuntimeError(
                f"The installed {label} configuration is missing or invalid. "
                "Run scripts/install_local_services.py to restore the silent services."
            ) from None
        environment = config.get("EnvironmentVariables", {}) if isinstance(config, dict) else {}
        if not (
            isinstance(config, dict)
            and config.get("Label") == label
            and config.get("ProgramArguments") == [str(expected_script)]
            and config.get("WorkingDirectory") == str(self.root)
            and config.get("KeepAlive") is True
            and isinstance(environment, dict)
            and all(environment.get(key) == value for key, value in {
                "MAXIMUS_SILENT": "1", "MAXIMUS_TTS": "0", "MAXIMUS_DUCK": "0",
            }.items())
            and self.root.is_dir()
            and expected_script.is_file()
        ):
            raise RuntimeError(
                f"The installed {label} configuration is not the expected silent Maximus job. "
                "Run scripts/install_local_services.py to restore the silent services."
            )
        return path

    def _bootstrap(self, label: str, path: Path) -> None:
        # launchd can briefly return EIO after bootout. Retrying only bootstrap
        # cannot terminate a racing job or disrupt its active LLM context.
        for attempt in range(4):
            result = self._run("bootstrap", self.domain, str(path))
            if result.returncode == 0:
                return
            if result.returncode != 5:
                raise RuntimeError(
                    f"Could not start {label} (launchctl exit {result.returncode})."
                )
            # A second desktop invocation may have loaded it first.
            if self._loaded(label):
                return
            if attempt == 3:
                raise RuntimeError(
                    f"Could not start {label} (launchctl exit {result.returncode})."
                )
            time.sleep(0.25 * (2 ** attempt))

    def _ensure_service(self, label: str, validated: Path | None = None) -> None:
        if self._loaded(label):
            return
        self._bootstrap(label, validated or self._validate_plist(label))

    def ensure_running(self) -> None:
        """Restore unloaded installed jobs; leave loaded jobs/context intact."""
        with self._lock:
            for label in SERVICES:
                self._ensure_service(label)

    def restart_daemon(self) -> None:
        """Explicit menu action; never restart the web job or shared Ollama."""
        with self._lock:
            label = "com.maximus.assistant"
            path = self._validate_plist(label)
            self._ensure_service(label, validated=path)
            result = self._run("kickstart", "-k", f"{self.domain}/{label}")
            if result.returncode != 0:
                raise RuntimeError(
                    f"Could not restart {label} (launchctl exit {result.returncode})."
                )

    def stop_all(self) -> None:
        """Unload both KeepAlive jobs, keeping their installed plists for next launch."""
        errors = []
        with self._lock:
            # Try every job even if one operation fails. Nothing here touches the
            # independently installed/shared Ollama service or removes a plist.
            for label in reversed(SERVICES):
                try:
                    if not self._loaded(label):
                        continue
                    result = self._run("bootout", f"{self.domain}/{label}")
                    if result.returncode not in (0, ABSENT_SERVICE):
                        raise RuntimeError(
                            f"Could not stop {label} (launchctl exit {result.returncode})."
                        )
                except RuntimeError as error:
                    errors.append(str(error))
        if errors:
            raise RuntimeError("Maximus could not quit completely. " + " ".join(errors))
