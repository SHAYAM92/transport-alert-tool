import os
import atexit
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from flask import Flask, jsonify, render_template

from monitor import get_alerts, get_status, init_db, run_monitor


BASE_DIR = Path(__file__).resolve().parent
app = Flask(__name__, template_folder=str(BASE_DIR / "templates"))


def start_scheduler() -> BackgroundScheduler:
    interval = int(os.getenv("MONITOR_INTERVAL_MINUTES", "15"))
    scheduler = BackgroundScheduler(daemon=True)
    scheduler.add_job(
        run_monitor,
        "interval",
        minutes=interval,
        id="transport-monitor",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.start()
    atexit.register(scheduler.shutdown)
    return scheduler


@app.route("/")
def dashboard():
    return render_template(
        "index.html",
        alerts=get_alerts(),
        status=get_status(),
        enable_run=True,
    )


@app.route("/api/alerts")
def alerts_api():
    return jsonify(get_alerts())


@app.route("/api/status")
def status_api():
    return jsonify(get_status())


@app.route("/api/run", methods=["POST"])
def run_api():
    result = run_monitor()
    return jsonify(result)


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    init_db()
    start_scheduler()
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("FLASK_PORT", "5000")),
        debug=False,
    )
