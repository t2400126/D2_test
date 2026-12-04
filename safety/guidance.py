
"""
回答内容に応じた次の行動案内。
社員が選んだ項目ごとに、決まった典型文を表示する。
AIは使用せず、同じ選択なら必ず同じ文になる。
"""

# 質問の表示順と見出し
QUESTIONS = [
    ("condition", "本人の安否"),
    ("family_status", "家族の安否"),
    ("location", "現在地"),
    ("attendance", "出社可否"),
]

# 選択肢ごとの典型文
GUIDANCE_TEXT = {
    "condition": {
        "ok": (
            "ご無事で何よりです。余震や二次災害に注意し、安全な場所で過ごしてください。"
            "会社からの連絡を、引き続きご確認ください。"
        ),
        "minor": (
            "応急手当を行い、無理をせず安静にしてください。"
            "症状が悪化する場合や不安がある場合は、早めに医療機関を受診してください。"
        ),
        "severe": (
            "重傷の場合は無理に動かず、119番（救急）に連絡し、周囲に助けを求めてください。"
            "会社への連絡は、安全が確保されてからで構いません。"
        ),
    },

    "family_status": {
        "all_ok": (
            "ご家族がご無事で何よりです。"
            "引き続き、ご家族と連絡が取れる状態を保ってください。"
        ),
        "damaged": (
            "ご家族の安全確保と対応を最優先してください。"
            "支援が必要な場合は、総務課へ連絡してください。"
        ),
    },

    "location": {
        "home": (
            "自宅で待機できる場合は、そのまま待機してください。"
            "建物に被害がある場合は、安全な場所へ避難してください。"
        ),
        "shelter": (
            "避難所の係員の指示に従い、安全を最優先に行動してください。"
        ),
        "other": (
            "現在地が安全か確認し、危険がある場合は安全な場所へ移動してください。"
            "移動が難しい場合は、総務課へ連絡してください。"
        ),
    },

    "attendance": {
        "can": (
            "出社前に、交通機関や道路の状況を確認してください。"
            "出社の指示は、会社から別途連絡します。無理な出社は控えてください。"
        ),
        "cannot": (
            "無理に出社せず、安全な場所で待機してください。"
            "出社できる見込みが立ったら、会社へ連絡してください。"
        ),
    },
}

# 共通の案内文
COMMON_NOTE = (
    "回答内容を変更する場合は、案内された回答用リンクから再度回答できます。"
)

# 特に注意が必要な選択
IMPORTANT = {
    ("condition", "severe"),
    ("family_status", "damaged"),
}


def build_guidance(r) -> list[dict]:
    """
    社員の選択に合う典型文を、質問の順に返す。
    """

    items = []

    for field, question in QUESTIONS:
        # 社員が選択した値
        value = getattr(r, field, None)

        # 選択肢の表示名
        answer_method = getattr(r, f"get_{field}_display", None)

        if callable(answer_method):
            answer = answer_method()
        else:
            answer = value or "未回答"

        # 選択された値に対応する案内文
        text = GUIDANCE_TEXT.get(field, {}).get(
            value,
            "選択内容に対応する案内はありません。必要に応じて会社へ確認してください。"
        )

        items.append({
            "question": question,
            "answer": answer,
            "text": text,
            "important": (field, value) in IMPORTANT,
        })

    return items
