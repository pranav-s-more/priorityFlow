# PriorityFlow

PriorityFlow is a local-first calendar and task planner. The React interface talks to a FastAPI service on loopback; the service stores all persistent product data in JSON files in `data/`. No login, hosted service, database server, or Docker is used.

## Start

Requirements: Python 3.10 or newer and Node.js 18 or newer.

### Windows

Run `start.bat`. It creates a Python virtual environment, installs the backend and frontend dependencies, initializes JSON storage, and opens the app UI at <http://localhost:5173>. Port `8000` is the backend API, not a website to use directly: its root URL (`http://localhost:8000/`) has no page and returns `404` by design. Open <http://localhost:8000/docs> for interactive API documentation, or an endpoint such as <http://localhost:8000/api/tasks> to see task data as JSON.

### Linux or macOS

Run `chmod +x start.sh && ./start.sh`. The UI and API use the same URLs as above. Open the UI on port `5173`; use port `8000` only for API endpoints or API docs. Close the terminal to stop both processes.

To start manually, install `backend/requirements.txt`, run `uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000` from this directory, then run `npm install && npm run dev` from `frontend/`.

### Start automatically when you sign in to Windows

Run `powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1` from this folder. Task Scheduler will launch `start.bat` at your next sign-in. To remove automatic startup, run `powershell -ExecutionPolicy Bypass -File .\remove-autostart.ps1`. This starts the app after user sign-in, not before sign-in at boot. Keep the startup task enabled for reminders to run in the background.

## Data and backups

The service initializes the task files plus `goals.json`, `milestones.json`, `learning_resources.json`, `lessons.json`, `study_sessions.json`, and `study_plans.json` under `data/`, plus `attachments/` and `backups/`. Missing files are created without replacing existing user data. JSON operations use a process and file lock, a temporary file, `fsync`, and atomic replacement. Before rewrites, the previous file is copied to `data/backups/`. Corrupt JSON is reported and left untouched. A full backup can be created from Settings or `POST /api/backups`; restore first snapshots current data. For scheduled task and goal reminders, keep the backend running. For alerts when the UI and backend are closed, configure your operating system to launch the backend at login; browser notifications alone cannot run after both have closed.

For a different data path, set `PRIORITYFLOW_DATA` before starting the API. Bind to loopback only; the API is designed for local use and does not provide authentication for LAN exposure.

## Features

- Month, week, and day calendar views; filters for tasks, goal activities, milestones, completed, and overdue items; drag tasks and goal activities to reschedule.
- Task creation, editing, completion, deletion, duplication/rescheduling through API, priorities, statuses, subtasks, dependencies, search, and filtered task views.
- Dynamic deadline countdown, urgency scoring, upcoming and overdue views, summary dashboard, weekly productivity and priority charts, and analytics.
- JSON/CSV export, validated JSON task import, local attachments API, full JSON backup and restore API, persistent settings, and focus session API.
- APScheduler reminder polling and deduplicated in-app notification history while the API process is running.
- Goal tracking with lecture or manual progress, milestones, learning resources, lesson-count and duration-weighted progress, pause/resume/complete/cancel actions, feasibility estimates, daily recommendations, and an Eisenhower-style criticality matrix.
- Goal cards on the dashboard and Goals page open the selected goal's details. Progress edits and goal actions live in the detail view.
- Active incomplete goals generate one linked study activity for each selected weekday. The calendar keeps a rolling 14-day window, including after the target date; overdue goals show a warning and recalculate their daily lecture target. Paused, cancelled, completed, or fully completed lecture goals stop generating activities.
- Completing a lecture activity records the actual lecture count and updates the parent goal by the difference. Reopening or correcting a completed activity reverses or applies only that difference; completed study history is preserved.
- Dashboard summary cards open filtered task views; today's priority list includes ordinary tasks and goal activities scheduled for today, and completed tasks remain available in the dashboard.
- Goal study reminders use the existing scheduler and are suspended for paused, completed, or cancelled goals. Goal deadlines also create deduplicated notifications.
- Goal mutations refresh the dashboard and goal views immediately. If a mutation response is lost, the frontend verifies saved state with a read-only request and does not replay the mutation.

Goal routes are available under `/api/goals`, `/api/milestones`, `/api/study-plans`, `/api/learning-resources`, `/api/lessons`, `/api/study-sessions`, `/api/study-planner`, `/api/learning/analytics`, and `/api/criticality-matrix`. The dashboard's Completed card counts completed tasks across all scheduled dates; weekly completion remains scoped to the current week.

Study session creation and missed-session adaptation are exposed through the API but do not yet have full dedicated screens. Lesson bulk import currently accepts JSON. Goal recommendations are deterministic and explain deadline, importance, and feasibility factors. The planner does not fetch lesson catalogs or watch history from external platforms.

## Tests

From the project root, run backend tests with `backend\.venv\Scripts\python.exe -m pytest backend/tests -q` on Windows, or activate `backend/.venv` and run `python -m pytest backend/tests -q` on Linux/macOS. Frontend checks: `cd frontend && npm test` and `npm run build`.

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
  goals.json
  milestones.json
  learning_resources.json
  lessons.json
  study_sessions.json
  study_plans.json
  attachments/
  backups/
```
