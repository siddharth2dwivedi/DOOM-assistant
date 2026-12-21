"""Universal installed-apps index reading Windows Start Menu (Get-StartApps + shortcuts).

No per-app config entries required. Launches safely via AppUserModelID (shell:AppsFolder)
or shortcut path using os.startfile / subprocess argument lists (never shell=True).
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from typing import Any

from doom.resolver import ResolveResult, resolve_name


@dataclass(frozen=True)
class InstalledApp:
    name: str
    app_id: str


class AppsIndex:
    """In-memory index of Windows Start Menu apps built from Get-StartApps."""

    def __init__(self) -> None:
        self._apps: list[InstalledApp] = []
        self._loaded = False

    def refresh(self) -> int:
        """Query Windows Start Menu apps safely using a fixed PowerShell argument list."""
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress",
                ],
                capture_output=True,
                text=True,
                timeout=12,
                shell=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                self._apps = []
                self._loaded = True
                return 0
            data = json.loads(proc.stdout)
            rows = data if isinstance(data, list) else [data]
            apps: list[InstalledApp] = []
            for row in rows:
                name = str(row.get("Name") or "").strip()
                aid = str(row.get("AppID") or "").strip()
                if name and aid:
                    apps.append(InstalledApp(name=name, app_id=aid))
            self._apps = apps
            self._loaded = True
            return len(apps)
        except Exception:
            self._loaded = True
            return len(self._apps)

    def ensure_loaded(self) -> None:
        if not self._loaded:
            self.refresh()

    def names(self) -> list[str]:
        self.ensure_loaded()
        return [a.name for a in self._apps]

    def resolve(self, query: str) -> tuple[ResolveResult, InstalledApp | None]:
        self.ensure_loaded()
        res = resolve_name(query, [a.name for a in self._apps], source="installed Start Menu apps")
        if res.status == "unique" and res.best:
            for app in self._apps:
                if app.name == res.best:
                    return res, app
        return res, None

    def launch(self, app: InstalledApp) -> dict[str, Any]:
        """Launch an indexed Start Menu app via explorer shell:AppsFolder\\<AppID>."""
        target = f"shell:AppsFolder\\{app.app_id}"
        try:
            os.startfile(target)  # type: ignore[attr-defined]
            return {"ok": True, "message": f"Opened {app.name}."}
        except Exception:
            # Safe arg-list fallback (never shell=True)
            subprocess.Popen(["explorer.exe", target], shell=False)
            return {"ok": True, "message": f"Opened {app.name}."}
