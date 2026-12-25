"""一括AI判定をバックグラウンドで実行する処理。"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock, Thread

from django.db import close_old_connections
from django.utils import timezone

from .ai import assess_urgency
from .models import AlertRecipient as R
from .models import AIJudgmentJob


# 同時に実行するAI APIリクエスト数
MAX_WORKERS = 5

# 同一プロセス内でのジョブ二重起動を防止
_running_jobs = set()
_job_lock = Lock()


URGENCY_RANK = {
    R.Urgency.LOW: 1,
    R.Urgency.MID: 2,
    R.Urgency.HIGH: 3,
}


ANSWER_FIELDS = (
    "condition",
    "family_status",
    "location",
    "attendance",
    "comment",
)


def _answer_snapshot(recipient):
    """現在の回答内容を保存・比較するための辞書にする。"""

    return {
        field: getattr(recipient, field) or ""
        for field in ANSWER_FIELDS
    }


def _rule_urgency(recipient):
    """本人の回答からルールベースの基本緊急度を取得する。"""

    if recipient.condition == R.Condition.SEVERE:
        return R.Urgency.HIGH

    if recipient.condition == R.Condition.MINOR:
        return R.Urgency.MID

    return R.Urgency.LOW


def _run_ai_judgment_job(job_id):
    """AI判定ジョブ本体。DB更新はこのスレッドで順番に行う。"""

    close_old_connections()

    try:
        job = AIJudgmentJob.objects.get(pk=job_id)

        job.status = AIJudgmentJob.Status.RUNNING
        job.save(update_fields=["status"])

        recipients = list(
            R.objects.filter(
                alert=job.alert,
                answered_at__isnull=False,
            ).select_related("employee")
        )

        targets = []
        skipped_count = 0

        # --------------------------------------------------
        # AI判定対象を抽出
        # --------------------------------------------------
        for recipient in recipients:

            # ルールベースの基本緊急度
            base_urgency = _rule_urgency(recipient)

            # 緊急度が未設定ならルール判定を保存
            if not recipient.urgency:
                recipient.urgency = base_urgency
                recipient.urgency_source = R.UrgencySource.RULE
                recipient.urgency_reason = (
                    "本人の回答に基づくルール判定です。"
                )
                recipient.urgency_judged_at = (
                    recipient.answered_at or timezone.now()
                )
                recipient.save(update_fields=[
                    "urgency",
                    "urgency_source",
                    "urgency_reason",
                    "urgency_judged_at",
                ])

            snapshot = _answer_snapshot(recipient)

            # すでに同じ回答内容でAI判定済みならスキップ
            if recipient.ai_judged_answer == snapshot:
                skipped_count += 1
                continue

            # コメントがない社員はAI判定しない
            if not recipient.comment.strip():
                skipped_count += 1
                continue

            # ルール判定ですでに最高緊急度ならAI判定不要
            if base_urgency == R.Urgency.HIGH:
                skipped_count += 1
                continue

            targets.append({
                "recipient": recipient,
                "snapshot": snapshot,
                "base_urgency": base_urgency,
                "comment": recipient.comment,
            })

        job.total_count = len(targets)
        job.skipped_count = skipped_count
        job.processed_count = 0
        job.failed_count = 0
        job.raised_count = 0
        job.result = []

        job.save(update_fields=[
            "total_count",
            "skipped_count",
            "processed_count",
            "failed_count",
            "raised_count",
            "result",
        ])

        # 判定対象がなければそのまま完了
        if not targets:
            job.status = AIJudgmentJob.Status.COMPLETED
            job.completed_at = timezone.now()
            job.save(update_fields=[
                "status",
                "completed_at",
            ])
            return

        results = []

        # --------------------------------------------------
        # AI APIを最大5件並列で実行
        # --------------------------------------------------
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:

            future_map = {
                executor.submit(
                    assess_urgency,
                    item["comment"],
                ): item
                for item in targets
            }

            for future in as_completed(future_map):

                item = future_map[future]
                recipient = item["recipient"]

                job.processed_count += 1

                try:
                    ai_result = future.result()

                    ai_urgency = ai_result["urgency"]
                    ai_reason = ai_result.get("reason", "")

                    if ai_urgency not in URGENCY_RANK:
                        raise ValueError(
                            f"不正なAI緊急度: {ai_urgency}"
                        )

                    base_urgency = item["base_urgency"]

                    # AIがルール判定より高い場合だけ引き上げる
                    if (
                        URGENCY_RANK[ai_urgency]
                        > URGENCY_RANK[base_urgency]
                    ):
                        recipient.urgency = ai_urgency
                        recipient.urgency_reason = ai_reason
                        recipient.urgency_source = (
                            R.UrgencySource.AI
                        )
                        recipient.urgency_judged_at = timezone.now()

                        job.raised_count += 1

                        results.append({
                            "name": recipient.employee.name,
                            "from": base_urgency,
                            "to": ai_urgency,
                            "reason": ai_reason,
                        })

                    # AI判定済みの回答内容を記録
                    recipient.ai_judged_answer = item["snapshot"]

                    recipient.save(update_fields=[
                        "urgency",
                        "urgency_reason",
                        "urgency_source",
                        "urgency_judged_at",
                        "ai_judged_answer",
                    ])

                except Exception:
                    # 失敗した回答はAI判定済みにせず、次回再試行可能にする
                    job.failed_count += 1

                # 緊急度が上がった社員だけを結果に表示
                job.result = results

                job.save(update_fields=[
                    "processed_count",
                    "failed_count",
                    "raised_count",
                    "result",
                ])

        # --------------------------------------------------
        # ジョブ完了
        # --------------------------------------------------
        job.status = AIJudgmentJob.Status.COMPLETED
        job.completed_at = timezone.now()

        job.save(update_fields=[
            "status",
            "completed_at",
        ])

    except Exception as exc:
        try:
            job = AIJudgmentJob.objects.get(pk=job_id)
            job.status = AIJudgmentJob.Status.FAILED
            job.error_message = str(exc)
            job.completed_at = timezone.now()
            job.save(update_fields=[
                "status",
                "error_message",
                "completed_at",
            ])
        except Exception:
            pass

    finally:
        close_old_connections()

        with _job_lock:
            _running_jobs.discard(job_id)


def start_ai_judgment_job(job_id):
    """AI判定を別スレッドで開始する。"""

    with _job_lock:
        if job_id in _running_jobs:
            return

        _running_jobs.add(job_id)

    thread = Thread(
        target=_run_ai_judgment_job,
        args=(job_id,),
        daemon=True,
    )

    thread.start()