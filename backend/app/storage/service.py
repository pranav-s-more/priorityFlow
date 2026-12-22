"""Single-writer JSON persistence with atomic replacement and corruption protection."""
from __future__ import annotations
import json, os, shutil, tempfile, threading
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "tasks": [], "categories": [], "reminders": [], "notification_history": [],
    "task_history": [], "recurrence_rules": [], "focus_sessions": [],
    "settings": {"timezone":"Asia/Kolkata", "date_format":"DD MMM YYYY", "week_start":0,
                  "working_days":[0,1,2,3,4], "working_hours":8, "theme":"dark",
                  "notifications":True, "pomodoro_minutes":25, "break_minutes":5,
                  "default_reminders":[10080,4320,1440,0]},
}

class StorageError(RuntimeError): pass
class StorageService:
    def __init__(self, root: str | Path):
        self.root = Path(root); self.backups = self.root / "backups"; self.attachments = self.root / "attachments"
        self.lock = threading.RLock(); self.initialize()
    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True); self.backups.mkdir(exist_ok=True); self.attachments.mkdir(exist_ok=True)
        with self.lock:
            for name, default in DEFAULTS.items():
                p=self.root/f"{name}.json"
                if not p.exists(): self._atomic(p, default, backup=False)
                else: self.read(name) # fail loudly; never replace corrupt user data
    def _path(self, name):
        if name not in DEFAULTS: raise KeyError(name)
        return self.root/f"{name}.json"
    def read(self, name: str):
        with self.lock:
            try:
                with self._path(name).open(encoding="utf-8") as f: return json.load(f)
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                raise StorageError(f"{name}.json is invalid; original file was preserved: {e}") from e
    def _atomic(self, path: Path, value: Any, backup=True):
        if backup and path.exists():
            stamp=__import__('datetime').datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            shutil.copy2(path, self.backups/f"{path.stem}-{stamp}.json")
        fd,tmp=tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as f:
                json.dump(value,f,ensure_ascii=False,indent=2); f.flush(); os.fsync(f.fileno())
            os.replace(tmp,path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    def write(self,name,value):
        with self.lock: self._atomic(self._path(name), value)
    def append(self,name,item):
        with self.lock:
            data=self.read(name); data.append(item); self._atomic(self._path(name),data); return item
    def snapshot(self):
        with self.lock: return {k:self.read(k) for k in DEFAULTS}
    def restore(self, data):
        # Validate all target JSON values before any replacement; keep a full pre-restore snapshot.
        for k in DEFAULTS:
            if k in data: json.dumps(data[k])
        with self.lock:
            stamp=__import__('datetime').datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            snap=self.snapshot(); self._atomic(self.backups/f"full-{stamp}.json",snap,backup=False)
            changed=[]
            try:
                for k in DEFAULTS:
                    if k in data: self._atomic(self._path(k),data[k]); changed.append(k)
            except Exception:
                for k in changed: self._atomic(self._path(k),snap[k],backup=False)
                raise
