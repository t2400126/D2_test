
"""発報・トークン・疑似送信など、画面に依存しない業務ロジック。"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.db.models import F
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import get_random_string

from . import quake
from .models import (
    Alert,
    AlertRecipient,
    AutoAlertSetting,
    Employee,
    OperationLog,
    SentMessage,
)

logger = logging.getLogger(__name__)

# トークン署名用のsalt
TOKEN_SALT = "safety.answer-token"

DEFAULT_REMIND_TEXT = (
    "まだ安否の回答が確認できていません。\n"
    "下記リンクから至急回答してください。\n"
    "回答が難しい場合は総務課へ連絡してください。"
)


# ====================================================================
# トークン（django.core.signing）
# ====================================================================

def generate_token(alert, employee) -> str:
    """
    社員ごとの固有トークンを生成する。

    発報ID・社員ID・ランダムなnonceを、
    SECRET_KEYによる署名付きでエンコードする。
    """

    payload = {
        "a": alert.pk,
        "e": employee.pk,
        "n": get_random_string(8),
    }

    return signing.dumps(
        payload,
        salt=TOKEN_SALT,
        compress=True,
    )


def verify_token(token: str):
    """
    トークンから本人を特定する。

    戻り値:
        (AlertRecipient | None, 状態)

    状態:
        "ok"      有効
        "expired" 有効期限切れ
        "invalid" 不正
    """

    try:
        payload = signing.loads(
            token,
            salt=TOKEN_SALT,
        )
    except signing.BadSignature:
        return None, "invalid"

    recipient = (
        AlertRecipient.objects
        .select_related("alert", "employee")
        .filter(
            alert_id=payload.get("a"),
            employee_id=payload.get("e"),
            token=token,
        )
        .first()
    )

    if recipient is None:
        return None, "invalid"

    # 発報ごとの有効期限を確認
    lifetime = (
        recipient.alert.expires_at
        - recipient.alert.created_at
    ).total_seconds()

    try:
        signing.loads(
            token,
            salt=TOKEN_SALT,
            max_age=lifetime,
        )
    except signing.SignatureExpired:
        return recipient, "expired"
    except signing.BadSignature:
        return None, "invalid"

    if recipient.alert.is_expired:
        return recipient, "expired"

    return recipient, "ok"


# ====================================================================
# 操作ログ
# ====================================================================

def log_operation(user, action: str, detail: str = "") -> None:
    OperationLog.objects.create(
        user=user if getattr(user, "pk", None) else None,
        action=action,
        detail=detail[:300],
    )


# ====================================================================
# 発報対象
# ====================================================================

def target_employees(target: str = "all"):
    """
    発報対象を取得する。

    'all'      全社員
    'dept:<id>' 部署指定
    'site:<id>' 拠点指定
    """

    qs = Employee.objects.filter(is_active=True)

    kind, _, value = target.partition(":")

    if kind == "dept" and value.isdigit():
        qs = qs.filter(department_id=int(value))

    elif kind == "site" and value.isdigit():
        qs = qs.filter(site_id=int(value))

    return qs


# ====================================================================
# 発報作成
# ====================================================================

@transaction.atomic
def create_alert(
    *,
    subject,
    body,
    trigger,
    kind,
    reason="",
    created_by=None,
    employees=None,
):
    """
    発報を作成し、社員ごとに固有トークンを生成する。
    有効期限は発報ごとに設定する。
    """

    alert = Alert.objects.create(
        subject=subject,
        body=body,
        trigger=trigger,
        kind=kind,
        reason=reason,
        created_by=created_by,
        expires_at=(
            timezone.now()
            + timedelta(hours=settings.ALERT_LIFETIME_HOURS)
        ),
    )

    if employees is None:
        employees = Employee.objects.filter(is_active=True)

    AlertRecipient.objects.bulk_create(
        [
            AlertRecipient(
                alert=alert,
                employee=e,
                token=generate_token(alert, e),
            )
            for e in employees
        ]
    )

    return alert


def build_answer_url(recipient) -> str:
    """
    社員ごとの回答URLを生成する。
    """

    return (
        settings.SITE_BASE_URL.rstrip("/")
        + reverse(
            "safety:answer",
            args=[recipient.token],
        )
    )


# ====================================================================
# 疑似送信
# ====================================================================

def mail_is_demo() -> bool:
    """
    常に疑似送信を使用する。
    """

    return True


def build_message_text(recipient, body=None) -> str:
    """
    回答用URL付きメッセージを作成する。
    """

    expires = timezone.localtime(
        recipient.alert.expires_at
    ).strftime("%Y/%m/%d %H:%M")

    return (
        f"{recipient.employee.name} 様\n\n"
        f"{body or recipient.alert.body}\n\n"
        f"▼回答はこちら（名前の入力は不要です）\n"
        f"{build_answer_url(recipient)}\n\n"
        f"※このリンクの有効期限: {expires}\n"
    )


def send_to_recipients(
    recipients,
    *,
    body=None,
    kind=SentMessage.Kind.ISSUE,
):
    """
    回答用リンク付きメッセージを疑似送信する。

    実際のメール送信は行わず、
    SentMessageに送信内容を記録する。

    戻り値:
        (送信成功数, 失敗した社員名のリスト)
    """

    recipients = list(
        recipients.select_related("employee", "alert")
    )

    if not recipients:
        return 0, []

    sent_ids = []
    records = []

    for r in recipients:
        text = build_message_text(r, body)

        sent_ids.append(r.pk)

        records.append(
            SentMessage(
                recipient=r,
                kind=kind,
                subject=r.alert.subject,
                body=text,
                delivered=False,
            )
        )

    # 疑似送信履歴を保存
    SentMessage.objects.bulk_create(records)

    # 送信回数と最終送信日時を更新
    AlertRecipient.objects.filter(
        pk__in=sent_ids
    ).update(
        send_count=F("send_count") + 1,
        last_sent_at=timezone.now(),
    )

    return len(sent_ids), []


def delivery_notice(sent: int) -> str:
    """
    疑似送信の完了メッセージを返す。
    """

    return (
        f"【疑似送信】{sent}名への送信が完了しました。"
        "デモモードのため実際のメールは送信していません。"
        "「送信履歴・デモ用リンク」から各社員の回答画面を開けます。"
    )


# ====================================================================
# 発報からの経過時間
# ====================================================================

def elapsed_minutes(alert) -> int:
    """
    発報からの経過時間（分）。
    """

    return max(
        int(
            (timezone.now() - alert.created_at)
            .total_seconds() // 60
        ),
        0,
    )


def elapsed_text(alert) -> str:
    """
    発報からの経過時間を文字列で返す。
    """

    minutes = elapsed_minutes(alert)

    if minutes < 60:
        return f"{minutes}分"

    h, m = divmod(minutes, 60)

    return f"{h}時間{m}分" if m else f"{h}時間"


# ====================================================================
# 地震情報の確認と自動発報
# ====================================================================

def run_quake_check(
    *,
    simulate_pref=None,
    simulate_scale=50,
    user=None,
    now=None,
):
    """
    地震情報を確認し、条件を満たせば自動発報する。

    戻り値:
        {
            "status": 状態,
            "message": 表示用メッセージ,
            "alert": 発報したAlert | None
        }

    状態:
        disabled
        error
        no_event
        below
        cooldown
        alerted
    """

    setting = AutoAlertSetting.load()

    if not setting.enabled:
        return {
            "status": "disabled",
            "message": "自動発報はOFFです。",
            "alert": None,
        }

    now = now or timezone.now()

    # 動作確認用の擬似的な地震
    if simulate_pref:
        events = [
            {
                "id": f"simulated-{int(now.timestamp())}",
                "code": 551,
                "time": timezone.localtime(
                    now
                ).strftime("%Y/%m/%d %H:%M:%S.000"),
                "points": [
                    {
                        "pref": simulate_pref,
                        "scale": simulate_scale,
                    }
                ],
            }
        ]

    else:
        try:
            events = quake.fetch_events()

        except Exception as e:
            logger.warning(
                "地震情報の取得に失敗: %s",
                e,
            )

            return {
                "status": "error",
                "message": f"地震情報の取得に失敗しました: {e}",
                "alert": None,
            }

    if not events:
        return {
            "status": "no_event",
            "message": "地震情報はありませんでした。",
            "alert": None,
        }

    best = quake.pick_trigger_event(
        events,
        setting,
        max_age_minutes=settings.AUTO_ALERT_MAX_AGE_MINUTES,
        now=now,
    )

    newest_id = events[0].get("id", "")

    if newest_id and newest_id != setting.last_event_id:
        setting.last_event_id = newest_id
        setting.save(update_fields=["last_event_id"])

    if best is None:
        return {
            "status": "below",
            "message": (
                f"条件（{setting.region}・"
                f"{setting.get_min_scale_display()}）"
                "を満たす地震はありません。"
            ),
            "alert": None,
        }

    # 自動発報の連続実行を防止
    cooldown = now - timedelta(
        minutes=settings.AUTO_ALERT_COOLDOWN_MINUTES
    )

    if Alert.objects.filter(
        trigger=Alert.Trigger.AUTO,
        created_at__gte=cooldown,
    ).exists():
        return {
            "status": "cooldown",
            "message": "直前に自動発報済みのため、重複発報しません。",
            "alert": None,
        }

    scale, _event = best
    label = quake.scale_label(scale)

    alert = create_alert(
        subject=f"【安否確認】{setting.region}で{label}の地震が発生しました",
        body=(
            "地震が発生しました。"
            "下記リンクから安否・現在地・出社可否を回答してください。"
        ),
        trigger=Alert.Trigger.AUTO,
        kind=Alert.Kind.DISASTER,
        reason=f"{setting.region} {label}（自動）",
    )

    # 疑似送信
    sent, failed = send_to_recipients(
        alert.recipients.all()
    )

    log_operation(
        user,
        "自動発報",
        f"{alert.reason} / 送信{sent}名 / 失敗{len(failed)}名",
    )

    return {
        "status": "alerted",
        "alert": alert,
        "message": (
            f"自動発報しました（{alert.reason}）。"
            f"{delivery_notice(sent)}"
        ),
    }
