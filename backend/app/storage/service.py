"""Single-writer JSON persistence with atomic replacement and corruption protection."""
from __future__ import annotations
import json, os, shutil, tempfile, threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "tasks": [], "categories": [], "reminders": [], "notification_history": [],
    "task_history": [], "recurrence_rules": [], "focus_sessions": [],
    "settings": {"timezone":"Asia/Kolkata", "date_format":"DD MMM YYYY", "week_start":0,
                  "working_days":[0,1,2,3,4], "working_hours":8, "theme":"dark",
                  "notifications":True, "pomodoro_minutes":25, "break_minutes":5,
                  "default_reminders":[10080,4320,1440,0], "available_study_hours_per_day":2, "study_reminder_time":"09:00"},
    "goals": [], "milestones": [], "learning_resources": [], "lessons": [],
    "study_sessions": [], "study_plans": [],
}

class StorageError(RuntimeError): pass
class StorageService:
    def __init__(self, root: str | Path):
        self.root = Path(root); self.backups = self.root / "backups"; self.attachments = self.root / "attachments"
        self.lock = threading.RLock(); self._local=threading.local(); self.initialize()
    @contextmanager
    def _exclusive(self):
        """Serialize JSON mutations across threads and app processes."""
        self.lock.acquire(); depth=getattr(self._local,'depth',0); lock_file=None; locked=False
        try:
            if depth==0:
                lock_file=(self.root/'.priorityflow.lock').open('a+b')
                if os.name=='nt':
                    import msvcrt
                    lock_file.seek(0,os.SEEK_END)
                    if lock_file.tell()==0: lock_file.write(b'0'); lock_file.flush()
                    lock_file.seek(0); msvcrt.locking(lock_file.fileno(),msvcrt.LK_LOCK,1); locked=True
                else:
                    import fcntl
                    fcntl.flock(lock_file.fileno(),fcntl.LOCK_EX); locked=True
            self._local.depth=depth+1
            yield
        finally:
            self._local.depth=depth
            if depth==0 and lock_file:
                try:
                    if not locked: pass
                    elif os.name=='nt':
                        import msvcrt
                        lock_file.seek(0); msvcrt.locking(lock_file.fileno(),msvcrt.LK_UNLCK,1)
                    else:
                        import fcntl
                        fcntl.flock(lock_file.fileno(),fcntl.LOCK_UN)
                finally: lock_file.close()
            self.lock.release()
    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True); self.backups.mkdir(exist_ok=True); self.attachments.mkdir(exist_ok=True)
        with self._exclusive():
            for name, default in DEFAULTS.items():
                p=self.root/f"{name}.json"
                if not p.exists(): self._atomic(p, default, backup=False)
                else: self.read(name) # fail loudly; never replace corrupt user data
    def _path(self, name):
        if name not in DEFAULTS: raise KeyError(name)
        return self.root/f"{name}.json"
    def read(self, name: str):
        with self._exclusive():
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
        with self._exclusive(): self._atomic(self._path(name), value)
    def append(self,name,item):
        with self._exclusive():
            data=self.read(name); data.append(item); self._atomic(self._path(name),data); return item
    def snapshot(self):
        with self._exclusive(): return {k:self.read(k) for k in DEFAULTS}
    def restore(self, data):
        # Validate all target JSON values before any replacement; keep a full pre-restore snapshot.
        for k in DEFAULTS:
            if k in data: json.dumps(data[k])
        with self._exclusive():
            stamp=__import__('datetime').datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            snap=self.snapshot(); self._atomic(self.backups/f"full-{stamp}.json",snap,backup=False)
            changed=[]
            try:
                for k in DEFAULTS:
                    if k in data: self._atomic(self._path(k),data[k]); changed.append(k)
            except Exception:
                for k in changed: self._atomic(self._path(k),snap[k],backup=False)
                raise
