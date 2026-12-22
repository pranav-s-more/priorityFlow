# PriorityFlow

PriorityFlow is a local-first calendar and task planner. The React interface talks to a FastAPI service on loopback; the service stores all persistent product data in JSON files in `data/`. No login, hosted service, database server, or Docker is used.

## Start

Requirements: Python 3.10 or newer and Node.js 18 or newer.

### Windows

Run `start.bat`. It creates a Python virtual environment, installs the backend and frontend dependencies, initializes JSON storage, and opens the UI at <http://localhost:5173>. The API is at <http://localhost:8000> and its interactive docs are at <http://localhost:8000/docs>.

### Linux or macOS

Run `chmod +x start.sh && ./start.sh`. The UI and API use the same URLs as above. Close the terminal to stop both processes.

To start manually, install `backend/requirements.txt`, run `uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000` from this directory, then run `npm install && npm run dev` from `frontend/`.

### Start automatically when you sign in to Windows

Run `powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1` from this folder. Task Scheduler will launch `start.bat` at your next sign-in. To remove automatic startup, run `powershell -ExecutionPolicy Bypass -File .\remove-autostart.ps1`. This starts the app after user sign-in, not before sign-in at boot. Keep the startup task enabled for reminders to run in the background.

## Data and backups

The service initializes `tasks.json`, `categories.json`, `reminders.json`, `notification_history.json`, `task_history.json`, `recurrence_rules.json`, `focus_sessions.json`, and `settings.json` under `data/`, plus `attachments/` and `backups/`. JSON files are written through a single centralized service under a process-local lock, with a temporary file, `fsync`, and atomic replacement. Before ordinary rewrites, the previous file is copied to `data/backups/`. Corrupt JSON is reported and left untouched. A full backup can be created from Settings or `POST /api/backups`; restore first snapshots current data. For scheduled task deadline alerts, keep the backend running. For alerts when the UI and backend are closed, configure your operating system to launch the backend at login; browser notifications alone cannot run after both have closed.

For a different data path, set `PRIORITYFLOW_DATA` before starting the API. Bind to loopback only; the API is designed for local use and does not provide authentication for LAN exposure.

## Features

- Month, week, and day calendar views; drag tasks to reschedule; date-specific task list and workload.
- Task creation, editing, completion, deletion, duplication/rescheduling through API, priorities, statuses, subtasks, dependencies, search, and filtered task views.
- Dynamic deadline countdown, urgency scoring, upcoming and overdue views, summary dashboard, weekly productivity and priority charts, and analytics.
- JSON/CSV export, validated JSON task import, local attachments API, full JSON backup and restore API, persistent settings, and focus session API.
- APScheduler reminder polling and deduplicated in-app notification history while the API process is running.

Some advanced brief items have API foundations rather than complete polished screens: recurrence rules and exceptions, dependency editing, customizable reminder editor and desktop permission prompts, full Pomodoro controls, date-range analytics UI, workload suggestions, category management UI, and CSV import. The local data formats and API can be extended without changing storage engines.

## Tests

From the project root, activate the backend virtual environment and run `python -m pytest backend/tests -q`. Frontend checks: `cd frontend && npm test` and `npm run build`.

## Data directory shape

```text
data/
  tasks.json
  categories.json
  reminders.json
  notification_history.json
  task_history.json
  recurrence_rules.json
  focus_sessions.json
  settings.json
  attachments/
  backups/
```
