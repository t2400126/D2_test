
"""Cloudflare Workers AIの緊急度判定精度を評価する。"""

import argparse
import os
import sys
import time
from pathlib import Path

import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
)

# プロジェクトのルートをPythonの検索対象にする
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

# Django設定を読み込む
os.environ.setdefault(
    "DJANGO_SETTINGS_MODULE",
    "anpisite.settings",
)

import django
django.setup()

from safety.ai import assess_urgency, AIJudgmentError


LABELS = ["high", "mid", "low"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="評価件数。0なら全件",
    )
    args = parser.parse_args()

    csv_path = Path(__file__).resolve().parent / "anpi_test_90.csv"

    df = pd.read_csv(csv_path, encoding="utf-8-sig")

    # 本人のコメントだけを対象にする
    df = df[df["subject"] == "本人"].copy()

    df["comment"] = (
        df["comment"].fillna("").astype(str).str.strip()
    )

    df = df[
        (df["comment"] != "")
        & df["urgency"].isin(LABELS)
    ].reset_index(drop=True)

    if args.limit > 0:
        df = df.head(args.limit)

    print(f"評価対象：{len(df)}件")
    print("Cloudflare AIによる判定を開始します。")

    results = []

    for index, row in df.iterrows():
        comment = row["comment"]
        correct = row["urgency"]

        print(
            f"[{index + 1}/{len(df)}] "
            f"AI判定中..."
        )

        try:
            result = assess_urgency(comment)
            predicted = result["urgency"]
            reason = result["reason"]
            error = ""

        except AIJudgmentError as e:
            predicted = ""
            reason = ""
            error = str(e)

        results.append({
            "scenario_id": row["scenario_id"],
            "comment": comment,
            "正解": correct,
            "AI判定": predicted,
            "判定理由": reason,
            "一致": correct == predicted if predicted else False,
            "エラー": error,
        })

        if error:
            print("  判定失敗:", error)
        else:
            print(
                f"  正解={correct} / AI={predicted} / "
                f"{'一致' if correct == predicted else '不一致'}"
            )

        # APIへの連続リクエストを少し緩和
        time.sleep(0.3)

    result_df = pd.DataFrame(results)

    output_path = (
        Path(__file__).resolve().parent
        / "cloudflare_evaluation_results.csv"
    )

    result_df.to_csv(
        output_path,
        index=False,
        encoding="utf-8-sig",
    )

    valid = result_df[result_df["AI判定"].isin(LABELS)]

    print("\n========== 評価結果 ==========")
    print("評価対象:", len(result_df))
    print("判定成功:", len(valid))
    print("判定失敗:", len(result_df) - len(valid))

    if len(valid) == 0:
        print("有効な判定結果がありません。")
        return

    accuracy = accuracy_score(
        valid["正解"],
        valid["AI判定"],
    )

    print(f"\n正解率: {accuracy:.2%}")

    print("\n分類レポート:")
    print(classification_report(
        valid["正解"],
        valid["AI判定"],
        labels=LABELS,
        zero_division=0,
    ))

    print("混同行列（行=正解、列=AI判定）")
    print("順序: high, mid, low")
    print(confusion_matrix(
        valid["正解"],
        valid["AI判定"],
        labels=LABELS,
    ))

    # 高緊急度の見逃しを確認
    high_miss = (
        (valid["正解"] == "high")
        & (valid["AI判定"] != "high")
    ).sum()

    print(f"\n高緊急度の見逃し: {high_miss}件")

    print("\n結果CSV:", output_path)


if __name__ == "__main__":
    main()
