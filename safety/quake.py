"""地震情報の取得と自動発報の判定（P2P地震情報 JSON API v2 を想定）。
※ 外部APIの仕様変更に備え、本番投入前に公式ドキュメントで項目名と震度値の対応を確認してください。
（第三者の解説の中には、震度値(45/50/55/60/65)と階級の対応を本ファイルと異なって記載しているものがある）
訓練・試験の電文が混ざらないかも、あわせて確認すること。
使用する項目: code(551=地震情報) / id / time / issue.type / earthquake.maxScale /
               points[].pref / points[].scale
"""
import json
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo
from django.utils import timezone
API_URL = "https://api.p2pquake.net/v2/history?codes=551&limit=10"
JST = ZoneInfo("Asia/Tokyo")
SCALE_LABELS = {10: "1", 20: "2", 30: "3", 40: "4", 45: "5弱", 50: "5強",
                55: "6弱", 60: "6強", 70: "7"}
def scale_label(scale: int) -> str:
    return "震度" + SCALE_LABELS.get(scale, str(scale))
def fetch_events(timeout: int = 10) -> list[dict]:
    with urllib.request.urlopen(API_URL, timeout=timeout) as res:
        return json.load(res)
def event_time(event: dict):
    """イベントの発表時刻（日本時間）。読み取れなければ None。"""
    try:
        return datetime.strptime(event["time"], "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=JST)
    except (KeyError, ValueError):
        return None
def max_scale_in_region(event: dict, region: str) -> int:
    scales = [p.get("scale", 0) for p in event.get("points", []) if p.get("pref") == region]
    return max(scales, default=0)
def pick_trigger_event(events, setting, *, max_age_minutes=30, now=None):
    """条件を満たす最大のイベントを返す（なければ None）。
    - 
    - 
新規イベント（setting.last_event_id より新しいもの）だけを対象にする
古すぎるイベント（max_age_minutes 超）は無視する → 有効化直後に過去の地震で誤発報しない
    """
    now = now or timezone.now()
    new_events = []
    for ev in events:                                  # APIは新しい順
        if ev.get("id") == setting.last_event_id:
            break
        new_events.append(ev)
    best = None
    for ev in new_events:
        if ev.get("code") != 551:
            continue
        t = event_time(ev)
        if t is None or (now - t).total_seconds() > max_age_minutes * 60:
            continue
        scale = max_scale_in_region(ev, setting.region)
        if scale >= setting.min_scale and (best is None or scale > best[0]):
            best = (scale, ev)
    return best