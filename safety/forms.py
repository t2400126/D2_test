
from django import forms

from .models import (
    Alert,
    AlertRecipient as R,
    AutoAlertSetting,
    Department,
    Site,
    Employee,
)


class AnswerForm(forms.Form):
    """社員の回答フォーム。選択肢はすべて必須。"""

    condition = forms.ChoiceField(
        label="1. 本人の安否",
        choices=R.Condition.choices,
        widget=forms.RadioSelect,
        error_messages={"required": "選択してください"},
    )

    family_status = forms.ChoiceField(
        label="2. 家族の安否",
        choices=R.Family.choices,
        widget=forms.RadioSelect,
        error_messages={"required": "選択してください"},
    )

    location = forms.ChoiceField(
        label="3.1 現在地",
        choices=R.Location.choices,
        widget=forms.RadioSelect,
        error_messages={"required": "選択してください"},
    )

    attendance = forms.ChoiceField(
        label="3.2 出社可否",
        choices=R.Attendance.choices,
        widget=forms.RadioSelect,
        error_messages={"required": "選択してください"},
    )

    comment = forms.CharField(
        label="4. 自由コメント（任意）",
        required=False,
        max_length=500,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "placeholder": "状況や困っていることがあれば入力してください",
            }
        ),
    )

    def missing_labels(self):
        """入力漏れ（選び忘れ）になっている項目の見出し。"""
        return [
            self.fields[name].label
            for name, errors in self.errors.as_data().items()
            if any(error.code == "required" for error in errors)
        ]


class IssueAlertForm(forms.Form):
    """手動発報フォーム。"""

    subject = forms.CharField(
        label="件名",
        max_length=200,
        initial="【安否確認】地震発生に伴う安否確認のお願い",
    )

    body = forms.CharField(
        label="本文",
        widget=forms.Textarea(attrs={"rows": 4}),
        initial=(
            "強い地震が発生しました。"
            "下記リンクから安否・現在地・出社可否を回答してください。"
        ),
    )

    kind = forms.ChoiceField(
        label="種別",
        choices=Alert.Kind.choices,
    )

    target = forms.ChoiceField(
        label="対象",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        active = Employee.objects.filter(is_active=True)

        choices = [
            ("all", f"全社員（{active.count()}名）")
        ]

        choices += [
            (
                f"dept:{d.pk}",
                f"部署: {d.name}（{active.filter(department=d).count()}名）",
            )
            for d in Department.objects.all()
        ]

        choices += [
            (
                f"site:{s.pk}",
                f"拠点: {s.name}（{active.filter(site=s).count()}名）",
            )
            for s in Site.objects.all()
        ]

        self.fields["target"].choices = choices


class AutoAlertForm(forms.ModelForm):
    """自動発報の条件。"""

    class Meta:
        model = AutoAlertSetting
        fields = ["enabled", "region", "min_scale"]
        labels = {
            "enabled": "自動発報",
            "region": "地域",
            "min_scale": "発報する震度",
        }
