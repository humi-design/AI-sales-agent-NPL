import os

from app import create_app
from app.services.scheduler_service import start_scheduler
from app.services.telegram_bot import start_polling

app = create_app()


if __name__ == "__main__":
    if not app.config.get("DISABLE_BACKGROUND_JOBS"):
        start_scheduler(app)
    if not app.config.get("DISABLE_TELEGRAM_POLLING"):
        start_polling(app)
    port = int(os.getenv("PORT", "12000"))
    app.run(
        host="0.0.0.0",
        port=port,
        debug=os.getenv("FLASK_DEBUG", "0") == "1",
        use_reloader=False,
    )
