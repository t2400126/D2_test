
from urllib.parse import urlencode

from django.contrib import messages
from django.db.models import Case, Count, IntegerField, Q, When
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import generic
from django.views.decorators.http import require_POST

from .forms import AnswerForm, AutoAlertForm, IssueAlertForm
from .guidance import COMMON_NOTE, build_guidance
from .models import (
    Alert,
    AlertRecipient as R,
    AutoAlertSetting,
    Department,
    OperationLog,
    SentMessage,
    Site,
)
from .services import (
    DEFAULT_REMIND_TEXT,
    build_answer_url,
    create_alert,
    delivery_notice,
    elapsed_minutes,
    elapsed_text,
    log_operation,
    run_quake_check,
    send_to_recipients,
    target_employees,
    verify_token,
)


ANSWER_FIELDS = (
    "condition",
    "family_status",
    "location",
    "attendance",
    "comment",
)

# 催促レベル
REMIND_LEVELS = {
    "normal": "通常",
    "strong": "強め",
    "urgent": "緊急",
}

URGENCY_ORDER = Case(
    When(urgency=R.Urgency.HIGH, then=0),
    When(urgency=R.Urgency.MID, then=1),
    When(urgency=R.Urgency.LOW, then=2),
    default=3,
    output_field=IntegerField(),
)


# ======================================================================
# ルールベースの判定処理
# ======================================================================

def rule_assess(recipient):
    """
    回答内容から緊急度を判定する。
    AIや外部APIは使用しない。
    """

    if recipient.condition == R.Condition.SEVERE:
        return R.Urgency.HIGH, "本人が重傷のため、優先対応が必要です。"

    if (
        recipient.condition == R.Condition.MINOR
        or recipient.family_status == R.Family.DAMAGED
    ):
        return R.Urgency.MID, "本人または家族に被害があるため、確認が必要です。"

    return R.Urgency.LOW, "回答内容から、通常の対応と判断しました。"


def rule_reminder_level(answered, total, elapsed_minutes):
    """
    回答率と発報からの経過時間によって催促レベルを判定する。
    """

    rate = round(answered * 100 / total) if total else 0

    if elapsed_minutes >= 60 or (elapsed_minutes >= 30 and rate < 50):
        return "urgent", "発報から時間が経過しているため、早急な確認が必要です。"

    if elapsed_minutes >= 15 or rate < 50:
        return "strong", "未回答者がいるため、再度の確認を推奨します。"

    return "normal", "現在の回答状況を確認してください。"


# ======================================================================
# 社員向け（トークンで本人を特定。ログイン不要）
# ======================================================================

def _resolve(token):
    """
    トークンから本人を特定する。
    不正なトークンは404にする。
    戻り値: (AlertRecipient, 有効期限切れか)
    """
    recipient, status = verify_token(token)

    if recipient is None:
        raise Http404("無効なリンクです")

    return recipient, status == "expired"


def _summary(data):
    return [
        ("本人の安否", R.Condition(data["condition"]).label),
        ("家族の安否", R.Family(data["family_status"]).label),
        ("現在地", R.Location(data["location"]).label),
        ("出社可否", R.Attendance(data["attendance"]).label),
        ("コメント", data["comment"] or "（なし）"),
    ]


def _save_answer(r, data):
    """
    回答内容を保存し、ルールベースで緊急度を判定する。
    """

    for name in ANSWER_FIELDS:
        setattr(r, name, data[name])

    r.answered_at = timezone.now()

    r.urgency, r.urgency_reason = rule_assess(r)
    r.urgency_source = R.UrgencySource.RULE
    r.urgency_judged_at = r.answered_at

    r.save()


def answer(request, token):
    """
    回答画面: 入力 → 確認 → 送信。
    送信済みでも有効期限内なら変更できる。
    """

    r, expired = _resolve(token)

    if expired:
        return render(
            request,
            "safety/expired.html",
            {"recipient": r},
            status=410,
        )

    if request.method == "POST":
        form = AnswerForm(request.POST)

        if "back" in request.POST:
            return render(
                request,
                "safety/answer.html",
                {"recipient": r, "form": form},
            )

        if not form.is_valid():
            ctx = {
                "recipient": r,
                "form": form,
                "missing_labels": form.missing_labels(),
            }
            return render(request, "safety/answer.html", ctx)

        data = form.cleaned_data

        if request.POST.get("confirmed") == "1":
            _save_answer(r, data)
            return redirect("safety:done", token=token)

        return render(
            request,
            "safety/confirm.html",
            {
                "recipient": r,
                "form": form,
                "summary": _summary(data),
            },
        )

    initial = (
        {n: getattr(r, n) for n in ANSWER_FIELDS}
        if r.is_answered
        else {}
    )

    form = AnswerForm(initial=initial)

    return render(
        request,
        "safety/answer.html",
        {"recipient": r, "form": form},
    )


class _AnsweredRecipientView(generic.DetailView):
    model = R
    context_object_name = "recipient"

    def get_object(self, queryset=None):
        recipient, _ = _resolve(self.kwargs["token"])
        return recipient

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()

        if not self.object.is_answered:
            return redirect(
                "safety:answer",
                token=self.object.token,
            )

        return super().get(request, *args, **kwargs)


class DoneView(_AnsweredRecipientView):
    template_name = "safety/done.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        ctx["summary"] = _summary({
            n: getattr(self.object, n)
            for n in ANSWER_FIELDS
        })

        return ctx


class GuidanceView(_AnsweredRecipientView):
    template_name = "safety/guidance.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        ctx["items"] = build_guidance(self.object)
        ctx["common_note"] = COMMON_NOTE

        return ctx


# ======================================================================
# 管理者向け
# ======================================================================

def _current_alert(request, params=None):
    """対象の発報。alertパラメータがなければ最新の発報。"""

    params = request.GET if params is None else params
    alert_id = params.get("alert")

    if alert_id:
        return get_object_or_404(Alert, pk=alert_id)

    return Alert.objects.first()


def _filter_recipients(alert, department="", site=""):
    qs = alert.recipients.all()

    if department:
        qs = qs.filter(employee__department_id=department)

    if site:
        qs = qs.filter(employee__site_id=site)

    return qs


def _filtered(request, alert):
    return _filter_recipients(
        alert,
        request.GET.get("department"),
        request.GET.get("site"),
    )


def _filter_qs(request, alert):
    keep = {
        "alert": alert.pk if alert else "",
        "department": request.GET.get("department", ""),
        "site": request.GET.get("site", ""),
    }

    return urlencode(keep)


def _filter_context(request, alert):
    return {
        "alert": alert,
        "filter_qs": _filter_qs(request, alert),
        "alerts": Alert.objects.all()[:20],
        "departments": Department.objects.all(),
        "sites": Site.objects.all(),
        "sel_department": request.GET.get("department", ""),
        "sel_site": request.GET.get("site", ""),
    }


def _refresh_context(request):
    """更新ボタン用のURLと最終更新時刻。"""

    return {
        "refresh_url": request.get_full_path(),
        "updated_at": timezone.now(),
    }


def _stats():
    return dict(
        total=Count("pk"),
        answered=Count(
            "pk",
            filter=Q(answered_at__isnull=False),
        ),
        unanswered=Count(
            "pk",
            filter=Q(answered_at__isnull=True),
        ),
        ok=Count(
            "pk",
            filter=Q(condition=R.Condition.OK),
        ),
        minor=Count(
            "pk",
            filter=Q(condition=R.Condition.MINOR),
        ),
        severe=Count(
            "pk",
            filter=Q(condition=R.Condition.SEVERE),
        ),
        family_damaged=Count(
            "pk",
            filter=Q(family_status=R.Family.DAMAGED),
        ),
    )


def _pct(part, whole):
    return round(part * 100 / whole) if whole else 0


def _build_dashboard(alert_id, department, site, tab):
    """ダッシュボードの集計を行う。キャッシュは使用しない。"""

    alert = Alert.objects.get(pk=alert_id)

    qs = _filter_recipients(alert, department, site)

    s = qs.aggregate(**_stats())
    s["rate"] = _pct(s["answered"], s["total"])

    bars = [
        ("無事", s["ok"], "ok"),
        ("軽傷", s["minor"], "minor"),
        ("重傷", s["severe"], "severe"),
        ("未回答", s["unanswered"], "none"),
    ]

    bars = [
        {
            "label": a,
            "count": c,
            "pct": _pct(c, s["total"]),
            "cls": k,
        }
        for a, c, k in bars
    ]

    by_dept = list(
        qs.order_by()
        .values("employee__department__name")
        .annotate(**_stats())
        .order_by("employee__department__name")
    )

    for row in by_dept:
        row["rate"] = _pct(row["answered"], row["total"])

    # 優先対応者
    priority_qs = qs.filter(
        answered_at__isnull=False,
        urgency__in=[R.Urgency.HIGH, R.Urgency.MID],
    )

    counts = priority_qs.aggregate(
        high=Count(
            "pk",
            filter=Q(urgency=R.Urgency.HIGH),
        ),
        mid=Count(
            "pk",
            filter=Q(urgency=R.Urgency.MID),
        ),
    )

    if tab in ("high", "mid"):
        priority_qs = priority_qs.filter(urgency=tab)

    rows = (
        priority_qs
        .select_related("employee__department", "employee__site")
        .annotate(order=URGENCY_ORDER)
        .order_by("order", "-answered_at")[:10]
    )

    priority = [
        {
            "urgency": r.urgency,
            "get_urgency_display": r.get_urgency_display(),
            "urgency_source": r.urgency_source,
            "source_label": r.get_urgency_source_display(),
            "judged_at": (
                timezone.localtime(
                    r.urgency_judged_at
                ).strftime("%H:%M")
                if r.urgency_judged_at
                else ""
            ),
            "name": r.employee.name,
            "department": str(r.employee.department),
            "site": str(r.employee.site),
            "condition": r.get_condition_display(),
            "family": r.get_family_status_display(),
            "comment": r.comment,
            "reason": r.urgency_reason,
        }
        for r in rows
    ]

    return {
        "s": s,
        "bars": bars,
        "by_dept": by_dept,
        "priority": priority,
        "p_counts": counts,
        "p_total": counts["high"] + counts["mid"],
        "built_at": timezone.now(),
    }


def dashboard(request):
    """管理者用ダッシュボード。"""

    alert = _current_alert(request)

    ctx = _filter_context(request, alert)
    ctx["nav"] = "dashboard"

    if not alert:
        return render(request, "safety/dashboard.html", ctx)

    tab = request.GET.get("u", "all")
    tab = tab if tab in ("all", "high", "mid") else "all"

    department = request.GET.get("department", "")
    site = request.GET.get("site", "")

    # キャッシュを使わず、その都度集計する
    data = _build_dashboard(
        alert.pk,
        department,
        site,
        tab,
    )

    ctx.update(data)

    ctx.update(
        tab=tab,
        updated_at=data["built_at"],
        refresh_url=request.get_full_path(),
        current_url=request.get_full_path(),
    )

    return render(request, "safety/dashboard.html", ctx)


class ResponseListView(generic.ListView):
    """回答一覧。緊急度の高い順。"""

    template_name = "safety/responses.html"
    context_object_name = "rows"

    def get_queryset(self):
        self.alert = _current_alert(self.request)

        if self.alert is None:
            return R.objects.none()

        get = self.request.GET

        qs = _filtered(
            self.request,
            self.alert,
        ).filter(answered_at__isnull=False)

        if get.get("condition"):
            qs = qs.filter(condition=get["condition"])

        if get.get("family"):
            qs = qs.filter(family_status=get["family"])

        if get.get("comment_only"):
            qs = qs.exclude(comment="")

        if get.get("priority"):
            qs = qs.filter(
                urgency__in=[R.Urgency.HIGH, R.Urgency.MID]
            )

        if get.get("q"):
            qs = qs.filter(
                employee__name__icontains=get["q"]
            )

        return (
            qs.select_related(
                "employee__department",
                "employee__site",
            )
            .annotate(order=URGENCY_ORDER)
            .order_by("order", "-answered_at")
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        ctx.update(
            _filter_context(self.request, self.alert)
        )

        ctx.update(_refresh_context(self.request))

        ctx.update(
            nav="responses",
            current_url=self.request.get_full_path(),
            conditions=R.Condition.choices,
            families=R.Family.choices,
            sel_condition=self.request.GET.get("condition", ""),
            sel_family=self.request.GET.get("family", ""),
        )

        return ctx


def issue_alert(request):
    """発報画面: 手動発報 / 自動発報の条件 / 発報履歴。"""

    setting = AutoAlertSetting.load()

    issue_form = IssueAlertForm()
    auto_form = AutoAlertForm(instance=setting)

    if request.method == "POST":

        if "save_auto" in request.POST:
            auto_form = AutoAlertForm(
                request.POST,
                instance=setting,
            )

            if auto_form.is_valid():
                setting = auto_form.save()

                log_operation(
                    request.user,
                    "自動発報の条件を保存",
                    str(setting),
                )

                messages.success(
                    request,
                    "自動発報の条件を保存しました。",
                )

                return redirect("safety:issue")

        else:
            issue_form = IssueAlertForm(request.POST)

            if issue_form.is_valid():
                cd = issue_form.cleaned_data
                employees = target_employees(cd["target"])

                if not employees.exists():
                    messages.error(
                        request,
                        "対象の社員がいません。",
                    )

                else:
                    alert = create_alert(
                        subject=cd["subject"],
                        body=cd["body"],
                        kind=cd["kind"],
                        trigger=Alert.Trigger.MANUAL,
                        created_by=request.user,
                        reason=f"手動発報（{request.user.get_username()}）",
                        employees=employees,
                    )

                    sent, failed = send_to_recipients(
                        alert.recipients.all()
                    )

                    log_operation(
                        request.user,
                        "手動発報",
                        f"{alert.subject} / 送信{sent}名",
                    )

                    messages.success(
                        request,
                        delivery_notice(sent),
                    )

                    if failed:
                        more = "ほか" if len(failed) > 10 else ""

                        messages.error(
                            request,
                            f"送信に失敗: {', '.join(failed[:10])}{more}",
                        )

                    return redirect(
                        f"{reverse('safety:dashboard')}?alert={alert.pk}"
                    )

    history = Alert.objects.annotate(
        sent=Count("recipients"),
        answered=Count(
            "recipients",
            filter=Q(recipients__answered_at__isnull=False),
        ),
    )[:10]

    for a in history:
        a.rate = _pct(a.answered, a.sent)

    ctx = {
        "nav": "issue",
        "issue_form": issue_form,
        "auto_form": auto_form,
        "setting": setting,
        "history": history,
        "logs": OperationLog.objects.select_related("user")[:10],
    }

    ctx.update(_refresh_context(request))

    return render(request, "safety/issue.html", ctx)


@require_POST
def quake_check(request):
    """地震情報を確認し、必要なら発報する。"""

    result = run_quake_check(user=request.user)

    log_operation(
        request.user,
        "地震情報を確認",
        result["message"],
    )

    if result["status"] == "alerted":
        messages.success(request, result["message"])

        return redirect(
            f"{reverse('safety:dashboard')}?alert={result['alert'].pk}"
        )

    show = (
        messages.error
        if result["status"] == "error"
        else messages.info
    )

    show(request, result["message"])

    return redirect("safety:issue")


def _unanswered_queryset(request, alert):
    return (
        _filtered(request, alert)
        .filter(answered_at__isnull=True)
        .select_related(
            "employee__department",
            "employee__site",
        )
        .order_by("employee__employee_id")
    )


def unanswered(request):
    """未回答者の確認と、催促メッセージの疑似送信。"""

    alert = _current_alert(request)

    if alert is None:
        return redirect("safety:issue")

    qs = _unanswered_queryset(request, alert)

    if request.method == "POST":

        if alert.is_expired:
            messages.error(
                request,
                "この発報は有効期限が切れているため再送できません。",
            )

        else:
            targets = qs.filter(
                pk__in=request.POST.getlist("ids")
            )

            body = request.POST.get("body", "").strip()

            sent, failed = send_to_recipients(
                targets,
                body=body or None,
                kind=SentMessage.Kind.REMIND,
            )

            log_operation(
                request.user,
                "未回答者へ再送",
                f"{alert.subject} / 送信{sent}名",
            )

            messages.success(
                request,
                delivery_notice(sent),
            )

            if failed:
                messages.error(
                    request,
                    f"送信に失敗: {', '.join(failed[:10])}",
                )

        return redirect(
            f"{reverse('safety:unanswered')}?{_filter_qs(request, alert)}"
        )

    total_stats = alert.recipients.aggregate(**_stats())

    level, level_reason = rule_reminder_level(
        answered=total_stats["answered"],
        total=total_stats["total"],
        elapsed_minutes=elapsed_minutes(alert),
    )

    ctx = _filter_context(request, alert)

    ctx.update(_refresh_context(request))

    ctx.update(
        level=level,
        level_label=REMIND_LEVELS[level],
        level_reason=level_reason,
        nav="unanswered",
        rows=qs,
        remind_text=DEFAULT_REMIND_TEXT,
        elapsed=elapsed_text(alert),
        rate=_pct(
            total_stats["answered"],
            total_stats["total"],
        ),
        s=total_stats,
    )

    return render(
        request,
        "safety/unanswered.html",
        ctx,
    )


def unanswered_status(request):
    """
    未回答者フォロー画面の更新用JSON。
    """

    alert = _current_alert(request)

    if alert is None:
        return JsonResponse(
            {"error": "発報がありません"},
            status=400,
        )

    st = alert.recipients.aggregate(**_stats())

    minutes = elapsed_minutes(alert)

    level, reason = rule_reminder_level(
        answered=st["answered"],
        total=st["total"],
        elapsed_minutes=minutes,
    )

    rows = [
        {
            "id": r.pk,
            "employee_id": r.employee.employee_id,
            "name": r.employee.name,
            "department": str(r.employee.department),
            "site": str(r.employee.site),
            "send_count": r.send_count,
            "last_sent": (
                timezone.localtime(
                    r.last_sent_at
                ).strftime("%-m/%-d %H:%M")
                if r.last_sent_at
                else ""
            ),
        }
        for r in _unanswered_queryset(request, alert)
    ]

    return JsonResponse({
        "answered": st["answered"],
        "total": st["total"],
        "unanswered": st["unanswered"],
        "rate": _pct(st["answered"], st["total"]),
        "elapsed": elapsed_text(alert),
        "elapsed_minutes": minutes,
        "expired": alert.is_expired,
        "level": level,
        "level_label": REMIND_LEVELS[level],
        "level_reason": reason,
        "updated_at": timezone.localtime().strftime("%H:%M:%S"),
        "rows": rows,
    })


def demo_links(request):
    """
    送信履歴・デモ用リンク。
    実際のメール送信は行わず、専用URLを表示する。
    """

    alert = _current_alert(request)

    ctx = _filter_context(request, alert)

    ctx.update(_refresh_context(request))
    ctx["nav"] = "demo"

    if alert:
        qs = (
            _filtered(request, alert)
            .select_related(
                "employee__department",
                "employee__site",
            )
            .prefetch_related("sent_messages")
            .order_by("employee__employee_id")
        )

        rows = list(qs)

        for r in rows:
            r.url = build_answer_url(r)

            msgs = list(
                r.sent_messages.order_by("-created_at")
            )

            r.last_message = msgs[0] if msgs else None

        ctx["rows"] = rows

    return render(
        request,
        "safety/demo_links.html",
        ctx,
    )
