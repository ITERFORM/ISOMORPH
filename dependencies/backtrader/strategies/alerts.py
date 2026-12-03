"""
AlertService — alert initialization, dispatch, and teardown.

Extracted from BaseStrategy. Receives the strategy (bt.Strategy instance)
as its first argument so it can read strategy.params, hold the
alert_loop/alert_thread/alert_manager attributes, and be called from
BaseStrategy.__init__ and BaseStrategy.stop().

Public API:
    AlertService.init(strategy, session="._")
    AlertService.send(strategy, message)
    AlertService.teardown(strategy)
"""

import asyncio
import os
import shutil
import threading
import time
import traceback
import uuid

# base.py is fully loaded before this module (package __init__ imports
# .base first; base.py imports .alerts only lazily inside methods), so a
# module-level import is safe — no circularity.
from .base import cgood, cerr


def _init(strategy, session="._"):
    """Initialize alert system with Telegram and Discord services if enabled.

    Returns the alert_manager on success, None otherwise.
    Sets strategy.alert_loop, strategy.alert_thread, strategy.alert_manager,
    strategy.telegram_service on success.
    """
    if not strategy.p.enable_alerts:
        return None

    try:
        from backtrader.brokers.jrrbroker import TelegramService
        from backtrader.dontcommit import (
            telegram_api_hash,
            telegram_api_id,
            telegram_channel,
        )

        base_session_file = ".base.session"
        new_session_file = f"{session}_{uuid.uuid4().hex}.session"

        if not os.path.exists(base_session_file):
            raise FileNotFoundError(
                f"Base session file '{base_session_file}' not found."
            )
        shutil.copy(base_session_file, new_session_file)
        print(cgood(f"✅ Copied base session to {new_session_file}"))

        strategy.alert_loop = asyncio.new_event_loop()

        # NOTE: telegram_channel_debug is not defined in dontcommit.py.
        # Falling back to telegram_channel when alert_channel is not set.
        alert_channel = strategy.p.alert_channel or telegram_channel
        strategy.telegram_service = TelegramService(
            api_id=telegram_api_id,
            api_hash=telegram_api_hash,
            session_file=new_session_file,
            channel_id=alert_channel,
        )

        async def init_services():
            from backtrader.brokers.jrrbroker import (
                AlertManager,
                DiscordService,
                discord_webhook_url,
            )
            await strategy.telegram_service.initialize(loop=strategy.alert_loop)
            return AlertManager(
                [strategy.telegram_service, DiscordService(discord_webhook_url)],
                loop=strategy.alert_loop,
            )

        def run_alert_loop():
            asyncio.set_event_loop(strategy.alert_loop)
            strategy.alert_manager = strategy.alert_loop.run_until_complete(
                init_services()
            )
            strategy.alert_loop.run_forever()

        strategy.alert_thread = threading.Thread(
            target=run_alert_loop, daemon=True
        )
        strategy.alert_thread.start()

        time.sleep(2)
        print(cgood("✅ Alert system initialized"))
        return strategy.alert_manager

    except Exception as e:
        print(cerr(f"❌ Error initializing alert system: {str(e)}"))
        traceback.print_exc()
        return None


def _send(strategy, message: str):
    """Send an alert if the alert system is active."""
    if (
        strategy.p.enable_alerts
        and hasattr(strategy, "alert_manager")
        and strategy.alert_manager
    ):
        try:
            strategy.alert_manager.send_alert(message)
        except Exception as e:
            print(cerr(f"Error sending alert: {str(e)}"))


def _teardown(strategy):
    """Stop alert loop, join thread, disconnect telegram client."""
    if hasattr(strategy, "alert_loop") and strategy.alert_loop:
        try:
            strategy.alert_loop.call_soon_threadsafe(strategy.alert_loop.stop)
        except Exception:
            pass

    if hasattr(strategy, "alert_thread") and strategy.alert_thread:
        try:
            strategy.alert_thread.join(timeout=5)
        except Exception:
            pass

    if hasattr(strategy, "telegram_service") and strategy.telegram_service:
        client = getattr(strategy.telegram_service, "client", None)
        if client:
            try:
                async def disconnect():
                    await client.disconnect()

                if strategy.alert_loop and strategy.alert_loop.is_running():
                    asyncio.run_coroutine_threadsafe(
                        disconnect(), strategy.alert_loop
                    )
            except Exception:
                pass


class AlertService:
    """
    Namespace object exposing the alert functions.

    Usage:
        AlertService.init(strategy, session="._")
        AlertService.send(strategy, message)
        AlertService.teardown(strategy)
    """
    init = staticmethod(_init)
    send = staticmethod(_send)
    teardown = staticmethod(_teardown)
