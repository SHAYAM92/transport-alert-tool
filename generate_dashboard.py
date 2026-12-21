from pathlib import Path

from app import app
from monitor import get_alerts, get_status


OUTPUT_PATH = Path(__file__).resolve().parent / "site" / "index.html"


def main() -> None:
    with app.test_request_context():
        html = app.jinja_env.get_template("index.html").render(
            alerts=get_alerts(),
            status=get_status(),
            enable_run=False,
        )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(html, encoding="utf-8")
    print(f"Generated {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
