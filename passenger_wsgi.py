import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from app import create_app
from app.services.telegram_bot import start_polling

application = create_app()

# Passenger has no __main__ block, so start Telegram polling here. The scheduler
# stays disabled on Passenger; use cron for daily discovery (see README).
if not application.config.get("DISABLE_TELEGRAM_POLLING"):
    start_polling(application)
