
import os
import django

# Djangoの設定
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "anpisite.settings")
django.setup()

from django.db import transaction
from django.utils import timezone

from safety.models import (
    Department,
    Site,
    Employee,
    Alert,
    AlertRecipient,
    SentMessage,
    OperationLog,
    AutoAlertSetting,
)

from safety.services import (
    create_alert,
    generate_token,
    send_to_recipients,
    build_answer_url,
)


@transaction.atomic
def seed_data():
    print("=== テストデータ投入開始 ===")

    # --------------------------------------------------
    # 1. 部署
    # --------------------------------------------------
    departments = {}

    for name in ["総務部", "営業部", "製造部"]:
        departments[name], created = Department.objects.get_or_create(
            name=name
        )
        print(f"部署: {name} {'作成' if created else '既存'}")

    # --------------------------------------------------
    # 2. 拠点
    # --------------------------------------------------
    sites = {}

    for name in ["本社", "甲府支店"]:
        sites[name], created = Site.objects.get_or_create(
            name=name
        )
        print(f"拠点: {name} {'作成' if created else '既存'}")

    # --------------------------------------------------
    # 3. 社員
    # --------------------------------------------------
    employee_data = [
        {
            "employee_id": "TEST001",
            "name": "テスト社員1",
            "email": "test001@example.invalid",
            "department": "総務部",
            "site": "本社",
        },
        {
            "employee_id": "TEST002",
            "name": "テスト社員2",
            "email": "test002@example.invalid",
            "department": "営業部",
            "site": "本社",
        },
        {
            "employee_id": "TEST003",
            "name": "テスト社員3",
            "email": "test003@example.invalid",
            "department": "製造部",
            "site": "甲府支店",
        },
        {
            "employee_id": "TEST004",
            "name": "テスト社員4",
            "email": "test004@example.invalid",
            "department": "総務部",
            "site": "甲府支店",
        },
    ]

    employees = []

    for data in employee_data:
        employee, created = Employee.objects.update_or_create(
            employee_id=data["employee_id"],
            defaults={
                "name": data["name"],
                "email": data["email"],
                "department": departments[data["department"]],
                "site": sites[data["site"]],
                "is_active": True,
            },
        )

        employees.append(employee)
        print(
            f"社員: {employee.name} "
            f"{'作成' if created else '更新'}"
        )

    # --------------------------------------------------
    # 4. 自動発報設定
    # --------------------------------------------------
    setting, created = AutoAlertSetting.objects.get_or_create(
        pk=1,
        defaults={
            "enabled": True,
            "region": "山梨県",
            "min_scale": 40,
        },
    )

    print(
        f"自動発報設定: "
        f"{'作成' if created else '既存'}"
    )

    # --------------------------------------------------
    # 5. テスト発報
    # --------------------------------------------------
    subject = "【テスト】安否確認システム動作確認"

    alert = (
        Alert.objects
        .filter(
            subject=subject,
            reason="seed_dataによるテスト発報",
            trigger="manual",
            kind="drill",
        )
        .order_by("-created_at")
        .first()
    )

    # 発報が存在しない、または期限切れなら新しく作成
    if alert is None or alert.is_expired:
        alert = create_alert(
            subject=subject,
            body=(
                "これは安否確認システムの動作確認用発報です。\n"
                "回答用リンクから本人の安否を回答してください。"
            ),
            trigger="manual",
            kind="drill",
            reason="seed_dataによるテスト発報",
            employees=employees,
        )
        print("テスト発報を作成しました。")
    else:
        print("既存のテスト発報を使用します。")

    # --------------------------------------------------
    # 6. 回答対象者の作成・取得
    # --------------------------------------------------
    recipients = {}

    for employee in employees:
        recipient, created = AlertRecipient.objects.get_or_create(
            alert=alert,
            employee=employee,
            defaults={
                "token": generate_token(alert, employee),
            },
        )

        recipients[employee.employee_id] = recipient

        print(
            f"回答対象: {employee.name} "
            f"{'作成' if created else '既存'}"
        )

    # --------------------------------------------------
    # 7. 回答状態の設定
    # --------------------------------------------------
    answer_data = {
        "TEST001": {
            "condition": "ok",
            "family_status": "all_ok",
            "location": "home",
            "attendance": "can",
            "comment": "本人・家族ともに無事です。",
            "urgency": "low",
            "urgency_reason": "本人・家族ともに無事",
        },
        "TEST002": {
            "condition": "minor",
            "family_status": "all_ok",
            "location": "home",
            "attendance": "cannot",
            "comment": "軽いけががあります。",
            "urgency": "mid",
            "urgency_reason": "本人に軽傷あり",
        },
        "TEST003": {
            "condition": "severe",
            "family_status": "damaged",
            "location": "shelter",
            "attendance": "cannot",
            "comment": "重傷のため避難所にいます。",
            "urgency": "high",
            "urgency_reason": "本人に重傷あり",
        },
    }

    for employee_id, recipient in recipients.items():
        if employee_id in answer_data:
            data = answer_data[employee_id]

            for field, value in data.items():
                setattr(recipient, field, value)

            recipient.answered_at = timezone.now()
            recipient.urgency_source = "rule"
            recipient.urgency_judged_at = timezone.now()

            recipient.save()

            print(
                f"{recipient.employee.name}: "
                "回答済みに設定"
            )

        else:
            # TEST004は未回答
            recipient.condition = ""
            recipient.family_status = ""
            recipient.location = ""
            recipient.attendance = ""
            recipient.comment = ""
            recipient.answered_at = None
            recipient.urgency = ""
            recipient.urgency_reason = ""
            recipient.urgency_source = ""
            recipient.urgency_judged_at = None

            recipient.save()

            print(
                f"{recipient.employee.name}: "
                "未回答に設定"
            )

    # --------------------------------------------------
    # 8. 疑似送信
    # --------------------------------------------------
    # まだ送信履歴がない対象者だけに疑似送信する
    unsent = alert.recipients.filter(send_count=0)

    sent_count, failed = send_to_recipients(
        unsent,
        kind=SentMessage.Kind.ISSUE,
    )

    print(f"疑似送信: {sent_count}名")
    print("実際のメール送信は行っていません。")

    # --------------------------------------------------
    # 9. 操作履歴
    # --------------------------------------------------
    OperationLog.objects.create(
        action="テストデータ投入",
        detail="部署・拠点・社員・テスト発報・回答状態を登録",
    )

    # --------------------------------------------------
    # 10. 回答URL表示
    # --------------------------------------------------
    print("\n=== 回答用URL ===")

    for employee_id, recipient in recipients.items():
        print(
            recipient.employee.name,
            build_answer_url(recipient),
        )

    print("\n=== 投入完了 ===")
    print(f"発報ID: {alert.pk}")
    print(f"回答対象者: {alert.recipients.count()}名")
    print(f"回答済み: {alert.recipients.filter(answered_at__isnull=False).count()}名")
    print(f"未回答: {alert.recipients.filter(answered_at__isnull=True).count()}名")


if __name__ == "__main__":
    seed_data()
