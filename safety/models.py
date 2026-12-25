
from django.conf import settings
from django.db import models
from django.utils import timezone


class Department(models.Model):
    """部署マスタ。"""

    name = models.CharField("部署名", max_length=50, unique=True)

    class Meta:
        verbose_name = verbose_name_plural = "部署"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Site(models.Model):
    """拠点マスタ。"""

    name = models.CharField("拠点名", max_length=50, unique=True)

    class Meta:
        verbose_name = verbose_name_plural = "拠点"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Employee(models.Model):
    """社員マスタ。"""

    employee_id = models.CharField("社員ID", max_length=20, unique=True)
    name = models.CharField("氏名", max_length=50)
    email = models.EmailField("メールアドレス", unique=True)
    phone = models.CharField("連絡先（電話）", max_length=20, blank=True)

    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        verbose_name="部署",
    )

    site = models.ForeignKey(
        Site,
        on_delete=models.PROTECT,
        verbose_name="拠点",
    )

    address = models.CharField("住所", max_length=200, blank=True)
    family = models.TextField("家族構成", blank=True)
    is_active = models.BooleanField("在籍（発報の対象）", default=True)

    class Meta:
        verbose_name = verbose_name_plural = "社員"
        ordering = ["employee_id"]

    def __str__(self):
        return self.name


class Alert(models.Model):
    """発報1回分。"""

    class Trigger(models.TextChoices):
        MANUAL = "manual", "手動"
        AUTO = "auto", "自動"

    class Kind(models.TextChoices):
        DISASTER = "disaster", "災害"
        DRILL = "drill", "訓練"

    subject = models.CharField("件名", max_length=200)
    body = models.TextField("本文")

    trigger = models.CharField(
        "方式",
        max_length=10,
        choices=Trigger.choices,
    )

    kind = models.CharField(
        "種別",
        max_length=10,
        choices=Kind.choices,
        default=Kind.DISASTER,
    )

    reason = models.CharField("きっかけ", max_length=200, blank=True)
    created_at = models.DateTimeField("発報日時", auto_now_add=True)
    expires_at = models.DateTimeField("有効期限")

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        verbose_name="発報者",
    )

    class Meta:
        verbose_name = verbose_name_plural = "発報"
        ordering = ["-created_at"]

    def __str__(self):
        return (
            f"{timezone.localtime(self.created_at):%Y/%m/%d %H:%M} "
            f"{self.subject}"
        )

    @property
    def is_expired(self):
        return timezone.now() >= self.expires_at


class AutoAlertEvent(models.Model):
    """自動発報済みの地震。続報による同一地震の重複発報を防ぐ。"""

    event_key = models.CharField(
        "地震イベントキー",
        max_length=32,
        unique=True,
    )
    p2p_id = models.CharField(
        "P2P情報ID",
        max_length=100,
        blank=True,
    )
    earthquake_time = models.DateTimeField("地震発生日時")
    alert = models.OneToOneField(
        Alert,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="auto_alert_event",
        verbose_name="自動発報",
    )
    created_at = models.DateTimeField("記録日時", auto_now_add=True)

    class Meta:
        verbose_name = verbose_name_plural = "自動発報済み地震"
        ordering = ["-earthquake_time"]

    def __str__(self):
        return self.earthquake_time.strftime("%Y/%m/%d %H:%M:%S")


class AlertRecipient(models.Model):
    """発報先の社員と回答内容。"""

    class Condition(models.TextChoices):
        OK = "ok", "無事"
        MINOR = "minor", "軽傷"
        SEVERE = "severe", "重傷"

    class Family(models.TextChoices):
        ALL_OK = "all_ok", "全員無事"
        DAMAGED = "damaged", "被害あり"

    class Location(models.TextChoices):
        HOME = "home", "自宅"
        SHELTER = "shelter", "避難所"
        COMPANY = "company", "会社"
        OTHER = "other", "その他"

    class Attendance(models.TextChoices):
        CAN = "can", "出社可能"
        CANNOT = "cannot", "出社不可"

    class Urgency(models.TextChoices):
        HIGH = "high", "高"
        MID = "mid", "中"
        LOW = "low", "低"

    class UrgencySource(models.TextChoices):
        AI = "ai", "AI判定"
        RULE = "rule", "ルール判定"

    alert = models.ForeignKey(
        Alert,
        on_delete=models.CASCADE,
        related_name="recipients",
        verbose_name="発報",
    )

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name="recipients",
        verbose_name="社員",
    )

    token = models.CharField(
        "トークン",
        max_length=255,
        unique=True,
        editable=False,
    )

    send_count = models.PositiveSmallIntegerField("送信回数", default=0)
    last_sent_at = models.DateTimeField("最終送信", null=True, blank=True)

    condition = models.CharField(
        "本人安否",
        max_length=10,
        choices=Condition.choices,
        blank=True,
    )

    family_status = models.CharField(
        "家族安否",
        max_length=10,
        choices=Family.choices,
        blank=True,
    )

    location = models.CharField(
        "現在地",
        max_length=10,
        choices=Location.choices,
        blank=True,
    )

    attendance = models.CharField(
        "出社可否",
        max_length=10,
        choices=Attendance.choices,
        blank=True,
    )

    comment = models.TextField("コメント", blank=True)
    answered_at = models.DateTimeField("回答日時", null=True, blank=True)

    urgency = models.CharField(
        "緊急度",
        max_length=5,
        choices=Urgency.choices,
        blank=True,
    )

    urgency_reason = models.CharField(
        "緊急度の理由",
        max_length=300,
        blank=True,
    )

    urgency_source = models.CharField(
        "判定方法",
        max_length=5,
        choices=UrgencySource.choices,
        blank=True,
    )

    urgency_judged_at = models.DateTimeField(
        "判定日時",
        null=True,
        blank=True,
    )

    ai_judged_answer = models.JSONField(
        "AI判定時の回答内容",
        default=dict,
        blank=True,
    )

    class Meta:
        verbose_name = verbose_name_plural = "発報先・回答"

        constraints = [
            models.UniqueConstraint(
                fields=["alert", "employee"],
                name="uniq_alert_employee",
            ),
        ]

        indexes = [
            models.Index(
                fields=["alert", "answered_at"],
                name="recipient_alert_answered_idx",
            ),
            models.Index(
                fields=["alert", "urgency"],
                name="recipient_alert_urgency_idx",
            ),
        ]

    def __str__(self):
        return f"{self.employee} / {self.alert}"

    @property
    def is_answered(self):
        return self.answered_at is not None

    @property
    def is_priority(self):
        """優先対応者 = 緊急度が高・中。"""
        return self.urgency in (
            self.Urgency.HIGH,
            self.Urgency.MID,
        )


class SentMessage(models.Model):
    """疑似送信したメッセージの記録。"""

    class Kind(models.TextChoices):
        ISSUE = "issue", "発報"
        REMIND = "remind", "再送"

    recipient = models.ForeignKey(
        AlertRecipient,
        on_delete=models.CASCADE,
        related_name="sent_messages",
        verbose_name="宛先",
    )

    kind = models.CharField(
        "種類",
        max_length=10,
        choices=Kind.choices,
    )

    subject = models.CharField("件名", max_length=200)
    body = models.TextField("本文")

    delivered = models.BooleanField(
        "実送信",
        default=False,
        help_text="False = 疑似送信（デモモード）",
    )

    created_at = models.DateTimeField("送信日時", auto_now_add=True)

    class Meta:
        verbose_name = verbose_name_plural = "送信メッセージ"
        ordering = ["-created_at"]

    def __str__(self):
        mode = "実送信" if self.delivered else "疑似送信"
        return f"{self.get_kind_display()} → {self.recipient.employee} ({mode})"


class AutoAlertSetting(models.Model):
    """自動発報の条件（システム全体で1件）。"""

    class Scale(models.IntegerChoices):
        S4 = 40, "震度4以上"

    enabled = models.BooleanField("自動発報", default=True)

    region = models.CharField(
        "地域",
        max_length=10,
        default="山梨県",
    )

    min_scale = models.PositiveSmallIntegerField(
        "震度",
        choices=Scale.choices,
        default=Scale.S4,
    )

    class Meta:
        verbose_name = verbose_name_plural = "自動発報の条件"

    def __str__(self):
        return (
            f"{self.region} {self.get_min_scale_display()}"
            f"（{'ON' if self.enabled else 'OFF'}）"
        )

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class AIJudgmentJob(models.Model):
    """一括AI判定の実行状況と結果。"""

    class Status(models.TextChoices):
        WAITING = "waiting", "待機中"
        RUNNING = "running", "実行中"
        COMPLETED = "completed", "完了"
        FAILED = "failed", "失敗"

    alert = models.ForeignKey(
        Alert,
        on_delete=models.CASCADE,
        related_name="ai_judgment_jobs",
        verbose_name="対象発報",
    )

    status = models.CharField(
        "処理状態",
        max_length=10,
        choices=Status.choices,
        default=Status.WAITING,
    )

    total_count = models.PositiveIntegerField(
        "判定対象人数",
        default=0,
    )

    processed_count = models.PositiveIntegerField(
        "処理済み人数",
        default=0,
    )

    raised_count = models.PositiveIntegerField(
        "緊急度上昇人数",
        default=0,
    )

    failed_count = models.PositiveIntegerField(
        "判定失敗人数",
        default=0,
    )

    skipped_count = models.PositiveIntegerField(
        "判定対象外人数",
        default=0,
    )

    result = models.JSONField(
        "判定結果",
        default=list,
        blank=True,
    )

    error_message = models.TextField(
        "エラー内容",
        blank=True,
    )

    created_at = models.DateTimeField(
        "開始日時",
        auto_now_add=True,
    )

    completed_at = models.DateTimeField(
        "完了日時",
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name = verbose_name_plural = "AI判定ジョブ"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["alert", "status"],
                name="ai_job_alert_status_idx",
            ),
        ]

    def __str__(self):
        return f"{self.alert} / {self.get_status_display()}"


class OperationLog(models.Model):
    """管理者の操作履歴。"""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        verbose_name="操作者",
    )

    action = models.CharField("操作", max_length=50)
    detail = models.CharField("内容", max_length=300, blank=True)
    created_at = models.DateTimeField("日時", auto_now_add=True)

    class Meta:
        verbose_name = verbose_name_plural = "操作履歴"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%Y/%m/%d %H:%M} {self.action}"