from django.contrib.admin.views.decorators import staff_member_required
from django.urls import path
from django.views.generic import RedirectView

from . import views

app_name = "safety"

staff = staff_member_required
employee = lambda view: view

urlpatterns = [
    path(
        "",
        RedirectView.as_view(pattern_name="safety:dashboard"),
        name="index",
    ),

    # 社員向け
    path("a/<str:token>/", views.answer, name="answer"),
    path(
        "a/<str:token>/done/",
        employee(views.DoneView.as_view()),
        name="done",
    ),
    path(
        "a/<str:token>/guidance/",
        employee(views.GuidanceView.as_view()),
        name="guidance",
    ),

    # 管理者向け
    path("manage/", staff(views.dashboard), name="dashboard"),
    path(
        "manage/responses/",
        staff(views.ResponseListView.as_view()),
        name="responses",
    ),
    path("manage/issue/", staff(views.issue_alert), name="issue"),
    path("manage/unanswered/", staff(views.unanswered), name="unanswered"),
    path(
        "manage/unanswered/status/",
        staff(views.unanswered_status),
        name="unanswered_status",
    ),
    path("manage/demo-links/", staff(views.demo_links), name="demo_links"),

    # 非同期AI判定
    path(
        "manage/ai-judge-all/",
        staff(views.ai_judge_all),
        name="ai_judge_all",
    ),
    path(
        "manage/ai-judge-status/",
        staff(views.ai_judge_status),
        name="ai_judge_status",
    ),
]