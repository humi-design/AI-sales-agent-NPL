import argparse
import sys

from app import create_app
from app.services.discovery import run_daily_discovery
from app.services.email_service import fetch_replies
from app.services.settings_service import integration_status, required_config_status


def _status():
    print("Configuration presence (values are never printed):")
    for item in required_config_status():
        state = "present" if item["present"] else ("missing" if item["required"] else "optional")
        print(f"  {item['name']}: {state} ({item['source']})")
    print("\nIntegration status:")
    for name, item in integration_status().items():
        print(f"  {name}: configured={item['configured']} connected={item['connected']} last={item['last_status']}")


def _telegram():
    from app.services.telegram_bot import test_connection, webhook_status

    result = test_connection()
    hook = webhook_status()
    print("Telegram diagnostics (values are never printed):")
    print("  mode: polling")
    print(f"  connection: {'ok' if result.get('ok') else 'failed'} — {result.get('message')}")
    print(f"  webhook configured: {hook.get('configured')}")
    if hook.get("pending_update_count"):
        print(f"  pending updates: {hook['pending_update_count']}")
    if hook.get("last_error"):
        print(f"  last webhook error: {hook['last_error']}")
    return 0 if result.get("ok") else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Nirmal AI Sales Assistant maintenance commands")
    parser.add_argument(
        "command", choices=["daily", "replies", "status", "telegram"], help="command to run"
    )
    args = parser.parse_args()
    app = create_app()
    with app.app_context():
        if args.command == "daily":
            job_id = run_daily_discovery(app, background=False)
            if job_id is None:
                print("Daily discovery is disabled in Settings.")
                return 1
            print(f"Daily discovery job {job_id} finished.")
        elif args.command == "replies":
            result = fetch_replies()
            print(result.get("message") or result)
            if not result.get("ok"):
                return 1
        elif args.command == "telegram":
            return _telegram()
        else:
            _status()
    return 0


if __name__ == "__main__":
    sys.exit(main())
