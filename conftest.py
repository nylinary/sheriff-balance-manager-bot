"""Pytest bootstrap: settings for tests, set before bot.config.settings loads.

Assigned rather than defaulted: tests drop tables, so they must never pick up a real
database from the environment or from .env.
"""

import os

os.environ["BOT_TOKEN"] = "42:test-token"
os.environ["POSTGRES_DSN"] = os.environ.get(
    "TEST_POSTGRES_DSN", "postgresql+asyncpg://localhost/sheriff_bot_test"
)
os.environ["ADMIN_IDS_RAW"] = "1"
os.environ["ADMIN_USERNAMES_RAW"] = "boss"
os.environ["WEB_PASSWORD"] = "correct horse battery"
os.environ["WEB_ALERT_IDS_RAW"] = "1"
os.environ["TIMEZONE"] = "Europe/Moscow"
