import json
import logging
import time

import websocket
from django.core.management.base import BaseCommand

from safety.quake import WS_URL
from safety.services import process_quake_event


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "P2P地震情報のWebSocketを常時受信し、条件に合う地震を自動発報する"

    reconnect_seconds = 5

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS(
            "P2P地震情報 WebSocket の受信を開始します。停止は Ctrl+C です。"
        ))

        while True:
            app = websocket.WebSocketApp(
                WS_URL,
                on_open=self.on_open,
                on_message=self.on_message,
                on_error=self.on_error,
                on_close=self.on_close,
            )

            try:
                app.run_forever(
                    ping_interval=30,
                    ping_timeout=10,
                )
            except KeyboardInterrupt:
                self.stdout.write("WebSocket受信を停止しました。")
                break
            except Exception as exc:
                logger.exception("WebSocket受信中に例外が発生しました")
                self.stderr.write(self.style.ERROR(str(exc)))

            self.stderr.write(
                self.style.WARNING(
                    f"WebSocketが切断されました。{self.reconnect_seconds}秒後に再接続します。"
                )
            )
            try:
                time.sleep(self.reconnect_seconds)
            except KeyboardInterrupt:
                self.stdout.write("WebSocket受信を停止しました。")
                break

    def on_open(self, ws):
        self.stdout.write(self.style.SUCCESS("P2P地震情報に接続しました。"))

    def on_message(self, ws, message):
        try:
            event = json.loads(message)
        except (TypeError, json.JSONDecodeError):
            logger.warning("JSONとして解析できないメッセージを受信しました")
            return

        if not isinstance(event, dict) or event.get("code") != 551:
            return

        try:
            result = process_quake_event(event, user=None)
        except Exception:
            logger.exception("地震情報の判定・自動発報に失敗しました")
            self.stderr.write(self.style.ERROR("地震情報の処理に失敗しました。ログを確認してください。"))
            return

        if result["status"] == "alerted":
            self.stdout.write(self.style.SUCCESS(result["message"]))
        elif result["status"] not in ("duplicate", "below", "too_old"):
            self.stdout.write(result["message"])

    def on_error(self, ws, error):
        logger.error("P2P WebSocket error: %s", error)
        self.stderr.write(self.style.ERROR(f"WebSocketエラー: {error}"))

    def on_close(self, ws, close_status_code, close_msg):
        logger.warning(
            "P2P WebSocket closed: code=%s message=%s",
            close_status_code,
            close_msg,
        )