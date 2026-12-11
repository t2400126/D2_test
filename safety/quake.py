"""P2P地震情報 JSON API v2 の地震情報を判定する補助関数。"""

from datetime import datetime
from zoneinfo import ZoneInfo

from django.utils import timezone


# P2P地震情報 JSON API v2 WebSocket API
WS_URL = "wss://api.p2pquake.net/v2/ws"
JST = ZoneInfo("Asia/Tokyo")

SCALE_LABELS = {
    10: "1",
    20: "2",
    30: "3",
    40: "4",
    45: "5弱",
    46: "5弱以上（推定）",
    50: "5強",
    55: "6弱",
    60: "6強",
    70: "7",
}


def scale_label(scale: int) -> str:
    """P2P地震情報の震度値を表示用文字列に変換する。"""
    return "震度" + SCALE_LABELS.get(int(scale), str(scale))


def event_time(event: dict):
    """earthquake.time（地震の発生時刻）を日本時間のdatetimeで返す。

    最上位の time は情報の受信日時なので使用しない。
    発生時刻を解釈できない場合は None を返す。
    """
    value = (event.get("earthquake") or {}).get("time")
    if not isinstance(value, str) or not value.strip():
        return None

    for fmt in ("%Y/%m/%d %H:%M:%S.%f", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=JST)
        except ValueError:
            pass

    return None


def event_key(event: dict) -> str | None:
    """同じ地震の続報を同一視するためのキー。

    P2Pの id は「情報」ごとのIDであり、同じ地震の続報では別IDに
    なることがある。そのため地震そのものの発生時刻をキーにする。
    """
    occurred_at = event_time(event)
    if occurred_at is None:
        return None
    return occurred_at.strftime("%Y%m%d%H%M%S")


def max_scale_in_region(event: dict, region: str) -> int:
    """指定都道府県内の観測点の最大震度を返す。"""
    points = event.get("points") or []
    scales = []

    for point in points:
        if point.get("pref") != region:
            continue
        try:
            scales.append(int(float(point.get("scale", 0))))
        except (TypeError, ValueError):
            continue

    return max(scales, default=0)