
from django.contrib import admin, messages
from django.utils import timezone

# AI機能は後日実装するため、現時点では変更対象外
#from .ai import assess_urgency

from .models import (
    Alert,
    AlertRecipient,
    AutoAlertEvent,
    AutoAlertSetting,
    Department,
    Employee,
    OperationLog,
    SentMessage,
    Site,
)

from .services import (
    delivery_notice,
    log_operation,
    send_to_recipients,
)


# 管理画面の表示設定
admin.site.site_header = "安否確認システム 管理"
admin.site.site_title = "安否確認システム"
admin.site.index_title = "データ確認"


# --------------------------------------------------
# 共通設定
# --------------------------------------------------

class ReadOnlyAdmin(admin.ModelAdmin):
    """マスタデータを管理画面から変更できないようにする。"""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# --------------------------------------------------
# 部署
# --------------------------------------------------

@admin.register(Department)
class DepartmentAdmin(ReadOnlyAdmin):
    search_fields = ("name",)


# --------------------------------------------------
# 拠点
# --------------------------------------------------

@admin.register(Site)
class SiteAdmin(ReadOnlyAdmin):
    search_fields = ("name",)


# --------------------------------------------------
# 社員
# --------------------------------------------------

@admin.register(Employee)
class EmployeeAdmin(ReadOnlyAdmin):
    list_display = (
        "employee_id",
        "name",
        "department",
        "site",
        "email",
        "phone",
        "is_active",
    )

    list_filter = (
        "department",
        "site",
        "is_active",
    )

    search_fields = (
        "employee_id",
        "name",
        "email",
    )


# --------------------------------------------------
# 発報先のインライン表示
# --------------------------------------------------

class AlertRecipientInline(admin.TabularInline):
    """発報の詳細画面に発報先ごとの回答状況を表示する。"""

    model = AlertRecipient
    extra = 0
    can_delete = False

    fields = (
        "employee",
        "condition",
        "family_status",
        "location",
        "attendance",
        "urgency",
        "answered_at",
    )

    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


# --------------------------------------------------
# 発報
# --------------------------------------------------

@admin.register(Alert)
class AlertAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "subject",
        "trigger",
        "kind",
        "answer_rate",
        "expires_at",
    )

    list_filter = (
        "trigger",
        "kind",
    )

    search_fields = ("subject",)

    inlines = [AlertRecipientInline]

    @admin.display(description="回答率")
    def answer_rate(self, obj):
        total = obj.recipients.count()
        answered = obj.recipients.filter(
            answered_at__isnull=False
        ).count()

        percentage = round(answered * 100 / total) if total else 0

        return f"{answered}/{total} ({percentage}%)"

    # 発報は発報画面から行う
    # トークン生成と疑似送信の記録が必要なため
    def has_add_permission(self, request):
        return False


# --------------------------------------------------
# 発報先・回答状況
# --------------------------------------------------

@admin.register(AlertRecipient)
class AlertRecipientAdmin(admin.ModelAdmin):
    list_display = (
        "employee",
        "alert",
        "answered",
        "condition",
        "urgency",
        "send_count",
        "last_sent_at",
    )

    list_filter = (
        "alert",
        "condition",
        "urgency",
        "employee__department",
        "employee__site",
    )

    search_fields = ("employee__name",)

    readonly_fields = ("token",)

    actions = ["resend"]

    @admin.display(boolean=True, description="回答済み")
    def answered(self, obj):
        return obj.is_answered

    @admin.action(description="選択した発報先にリマインドを疑似送信する（未回答・期限内のみ）")
    def resend(self, request, queryset):
        targets = queryset.filter(
            answered_at__isnull=True,
            alert__expires_at__gt=timezone.now(),
        )

        sent, failed = send_to_recipients(
            targets,
            kind=SentMessage.Kind.REMIND,
        )

        log_operation(
            request.user,
            "再送（管理サイト・疑似送信）",
            f"{sent}名",
        )

        self.message_user(
            request,
            f"{delivery_notice(sent)} 失敗 {len(failed)}件。",
            messages.SUCCESS,
        )


# --------------------------------------------------
# 自動発報設定
# --------------------------------------------------

@admin.register(AutoAlertSetting)
class AutoAlertSettingAdmin(admin.ModelAdmin):
    list_display = (
        "region",
        "min_scale",
        "enabled",
    )


# --------------------------------------------------
# 送信履歴
# --------------------------------------------------

@admin.register(SentMessage)
class SentMessageAdmin(ReadOnlyAdmin):
    list_display = (
        "created_at",
        "recipient",
        "kind",
        "delivered",
    )

    list_filter = (
        "kind",
        "delivered",
    )


# --------------------------------------------------
# 操作履歴
# --------------------------------------------------

@admin.register(OperationLog)
class OperationLogAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "user",
        "action",
        "detail",
    )

    list_filter = ("action",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(AutoAlertEvent)
class AutoAlertEventAdmin(ReadOnlyAdmin):
    """自動発報済み地震の記録。重複防止のため削除不可。"""

    list_display = (
        "earthquake_time",
        "event_key",
        "p2p_id",
        "alert",
    )
    search_fields = ("event_key", "p2p_id")
