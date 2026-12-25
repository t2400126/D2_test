"""Cloudflare Workers AIによる災害時の緊急度判定。"""

import json
import re
import urllib.error
import urllib.request

from django.conf import settings


SYSTEM_INSTRUCTION = """
あなたは災害時の安否確認トリアージ支援AIです。
被災者本人のコメントから、重症・緊急対応につながる兆候を抽出してください。

【危険症状】

1. クラッシュ症候群・圧迫による損傷
   ・瓦礫に手足や身体を挟まれていた
   ・身体の一部が長時間圧迫されていた
   ・手足のしびれや感覚の異常
   ・尿が茶色や赤っぽい
   ・圧迫されていた部位の強い痛みや腫れ

2. 低体温症・脱水
   ・震えが止まって眠くなった
   ・水分を十分に取れていない
   ・意識がもうろうとしている
   ・繰り返す嘔吐により水分が取れない

3. 頭部外傷・内臓損傷
   ・頭を打った後の吐き気
   ・腹部を打った後の痛み
   ・意識障害や強い頭痛

4. エコノミークラス症候群
   ・片足だけむくんでいる
   ・ふくらはぎの痛み

5. 呼吸困難・気道の異常
   ・あえぐような呼吸をしている
   ・明らかな呼吸困難がある
   ・喉が詰まった感じがあり、呼吸が苦しい
   ・呼吸するたびに異常な音がする
   ・呼吸状態が悪化している

6. 重篤な感染症が疑われる状態
   ・免疫抑制薬を使用している
   ・免疫機能が低下している状態で高熱がある
   ・高熱に加えて急激な体調悪化がある
   ・免疫抑制状態、高熱、急激な体調悪化が複数確認できる

7. 重大な事故・強い衝撃による外傷
   ・車外に投げ出された
   ・高所から転落した
   ・強い衝撃を全身に受けた
   ・事故後に全身の強い痛みがある
   ・事故後に頭部、胸部、腹部などに強い痛みがある

8. 脳卒中が疑われる症状**
   ・突然、片側の顔や腕、脚にしびれや脱力が生じた場合は、脳卒中の可能性を考慮して `high` とする。
   ・特に、片側の顔と腕のしびれ・脱力が同時に現れた場合は、意識障害や強い痛みがなくても `high` とする。
   ・症状が一時的に改善した場合でも、突然の片側の麻痺や脱力があった場合は、緊急性を軽視しない。

9. 以前からある症状の悪化**
   ・以前からある痛みでも、今回普段より強くなっている場合は、少なくとも `mid` とする。
   ・痛みの数値だけで緊急度を `low` に下げない。
   ・症状が急激に悪化している場合や、他の危険な兆候を伴う場合は `high` も検討する。

10. 一時的に治まった軽い症状**
  ・軽い吐き気などが一時的に発生していても、現在は治まっており、他に危険な症状がない場合は `low` とする。
  ・地震のあとに発生したという理由だけで、頭部外傷や内臓損傷などを推測して緊急度を引き上げない。
  ・頭部を打った、強い衝撃を受けた、意識を失ったなどの具体的な情報がある場合は、その情報を考慮して判定する。

【特に重要な判定ルール】

・瓦礫などに身体の一部が挟まれたり、強く圧迫された経験が明確に記載されている場合は、現在痛みや異常がない場合でも危険性を考慮してください。

・圧迫による筋肉や組織の損傷、クラッシュ症候群などの可能性があるため、原則として緊急度をmedium以上としてください。

・長時間の圧迫、手足のしびれ、強い痛み、腫れ、尿の色の異常などが記載されている場合は、highを検討してください。

・あえぐような呼吸、明らかな呼吸困難、呼吸状態の悪化などが記載されている場合は、生命に関わる可能性があるためhighとしてください。

・喉の詰まり感に加えて呼吸が苦しい場合や、異常な呼吸音と呼吸状態の悪化が確認できる場合もhighとしてください。

・息苦しさが続き、普段より呼吸が速いという症状だけの場合は、症状の程度や意識状態などを考慮してください。明らかな呼吸困難やあえぐような呼吸、意識障害などが確認できない場合は、直ちにhighと決めつけずmediumを検討してください。

・免疫抑制薬の使用や免疫機能の低下があり、高熱と急激な体調悪化が確認できる場合は、重篤な感染症などのおそれがあるためhighとしてください。

・高熱だけ、免疫抑制薬の使用だけで自動的にhighと判定しないでください。本 人の症状や体調の変化を合わせて判断してください。

【重大な事故・外傷に関する重要ルール】

・車外に投げ出された場合は、重大な外傷を負っている可能性を考慮してください。

・車外への投げ出しなどの強い衝撃と、全身の強い痛みが同時に記載されている場合は、緊急度をhighと判定してください。

・高所からの転落や強い衝撃の後に、全身の強い痛みや頭部、胸部、腹部の強い痛みがある場合も、重大な外傷の可能性を考慮してhighを検討してください。

・外見上の出血が少ないことや、具体的な損傷部位が書かれていないことだけを理由にmidやlowに下げないでください。

・頭部や内臓などに重大な損傷が隠れている可能性も考慮してください。

・事故に遭ったという事実だけで、すべてのケースをhighにしないでください。事故の状況と症状を組み合わせて判断してください。

・コメントに記載されていない骨折や内臓損傷などを、確定した事実として扱わないでください。

・本人が「無事」「軽症」と回答していても、コメントに記載された危険な状況を優先して評価してください。

・危険な状況が記載されていない場合は、コメントに明らかな緊急性が認められるかを判断してください。

・本人自身の状況だけを判定してください。家族の状況を本人の緊急度に含めないでください。

【緊急度】

high：
生命に関わる可能性があり、緊急対応が必要と考えられる状態。

medium：
医療機関への早急な相談・受診が必要と考えられる状態。

low：
コメントから明らかな緊急性が認められない状態。

【判定理由の表現ルール】

・判定理由は断定的な表現を避けてください。
・「〜の可能性があります」
  「〜のおそれがあります」
  「〜が考えられます」などの表現を使用してください。
・コメントから読み取れる危険性を簡潔に説明してください。
・医学的な診断を断定しないでください。
・コメントに記載されていない症状や状況を追加しないでください。
・危険性が確認できない場合は、その旨を説明してください。
・管理者が対応の必要性を判断できる具体的な理由にしてください。

この判定は医師による診断の代わりではありません。
緊急性が高い症状については、AIの判定結果にかかわらず
速やかな医療機関への連絡・救急対応を優先してください。

【出力形式】

JSONのみで出力してください。
Markdownのコードブロックや前置きは付けないでください。

{
  "urgency": "high | medium | low",
  "suspected_condition": "疑われる状態。なければnull",
  "reason": "管理者向けの簡潔な判定理由"
}
"""


class AIJudgmentError(Exception):
    """AI判定に関するエラー。"""


def assess_urgency(user_comment):
    """コメントをCloudflare Workers AIに送信して緊急度を判定する。"""

    account_id = getattr(settings, "CLOUDFLARE_ACCOUNT_ID", "")
    api_token = getattr(settings, "CLOUDFLARE_API_TOKEN", "")
    model = getattr(
        settings,
        "CLOUDFLARE_MODEL",
        "@cf/zai-org/glm-4.7-flash",
    )
    timeout = getattr(settings, "AI_TIMEOUT_SECONDS", 30)

    if not account_id:
        raise AIJudgmentError(
            "Cloudflare Account IDが設定されていません。"
        )

    if not api_token:
        raise AIJudgmentError(
            "Cloudflare API Tokenが設定されていません。"
        )

    if not model:
        raise AIJudgmentError(
            "Cloudflare AIモデルが設定されていません。"
        )

    if not isinstance(user_comment, str) or not user_comment.strip():
        raise AIJudgmentError("コメントを入力してください。")

    if len(user_comment) > 5000:
        raise AIJudgmentError(
            "コメントは5000文字以内にしてください。"
        )

    url = (
        "https://api.cloudflare.com/client/v4/accounts/"
        f"{account_id}/ai/run/{model}"
    )

    # Cloudflare Workers AIへの送信データ
    payload = {
        "messages": [
            {
                "role": "system",
                "content": SYSTEM_INSTRUCTION,
            },
            {
                "role": "user",
                "content": f"被災者本人のコメント：{user_comment}",
            },
        ],
        "temperature": 0,
        "max_completion_tokens": 1200,

        # GLM-4.7-Flashの推論モードを無効化
        "chat_template_kwargs": {
            "enable_thinking": False,
            "clear_thinking": True,
        },

        # JSON形式での出力を指定
        "response_format": {
            "type": "json_object",
        },
    }

    request = urllib.request.Request(
        url,
        data=json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    # Cloudflare APIへリクエストを送信
    try:
        with urllib.request.urlopen(
            request,
            timeout=timeout,
        ) as response:
            result = json.loads(
                response.read().decode("utf-8")
            )

    except urllib.error.HTTPError as exc:
        error_detail = exc.read().decode(
            "utf-8",
            errors="replace",
        )

        raise AIJudgmentError(
            f"Cloudflare APIエラー（HTTP {exc.code}）："
            f"{error_detail[:500]}"
        ) from exc

    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
    ) as exc:
        raise AIJudgmentError(
            "Cloudflare Workers AIとの通信に失敗しました。"
        ) from exc

    except json.JSONDecodeError as exc:
        raise AIJudgmentError(
            "Cloudflare APIの応答を読み取れませんでした。"
        ) from exc

    # API応答の確認
    if not isinstance(result, dict):
        raise AIJudgmentError(
            "Cloudflare APIの応答形式が不正です。"
        )

    if not result.get("success", False):
        errors = result.get("errors", [])

        detail = "; ".join(
            str(item.get("message", "不明なAPIエラー"))
            for item in errors
            if isinstance(item, dict)
        )

        raise AIJudgmentError(
            f"Cloudflare APIが判定に失敗しました："
            f"{detail[:300]}"
        )

    # Cloudflare APIの応答からAIの文章を取得
    try:
        model_result = result["result"]

        if not isinstance(model_result, dict):
            raise AIJudgmentError(
                "Cloudflare AIの応答形式が不正です。"
            )

        # response形式
        if isinstance(model_result.get("response"), str):
            response_text = model_result["response"]

        # choices形式
        elif isinstance(model_result.get("choices"), list):
            choices = model_result["choices"]

            if not choices:
                raise AIJudgmentError(
                    "Cloudflare AIから選択結果が返されませんでした。"
                )

            message = choices[0].get("message", {})
            response_text = message.get("content")

        else:
            raise AIJudgmentError(
                "Cloudflare AIの応答形式が不正です。"
                f"応答キー: {list(model_result.keys())}"
            )

    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise AIJudgmentError(
            "Cloudflare AIの応答を取得できませんでした。"
        ) from exc

    # AIから文章が返っているか確認
    if not isinstance(response_text, str) or not response_text.strip():
        raise AIJudgmentError(
            "AIから判定結果が返されませんでした。"
            f" 実際のCloudflare応答: "
            f"{json.dumps(model_result, ensure_ascii=False)[:2000]}"
        )

    # JSON以外の前置きやコードフェンスが付いた場合にも対応
    response_text = response_text.strip()

    response_text = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        response_text,
        flags=re.IGNORECASE,
    ).strip()

    # AIの回答をJSONとして解析
    try:
        judgment = json.loads(response_text)

    except json.JSONDecodeError:
        # 応答内にJSON以外の文章が混ざった場合にJSON部分を抽出
        match = re.search(
            r"\{.*\}",
            response_text,
            flags=re.DOTALL,
        )

        if not match:
            raise AIJudgmentError(
                "AIの判定結果がJSON形式ではありません。"
            )

        try:
            judgment = json.loads(match.group(0))

        except json.JSONDecodeError as exc:
            raise AIJudgmentError(
                "AIの判定結果を読み取れませんでした。"
            ) from exc

    if not isinstance(judgment, dict):
        raise AIJudgmentError(
            "AIの判定結果の形式が不正です。"
        )

    # 緊急度の取得
    urgency = judgment.get("urgency")

    # AIのmediumをDjangoモデルのmidに変換
    if urgency == "medium":
        urgency = "mid"

    if urgency not in ("high", "mid", "low"):
        raise AIJudgmentError(
            "緊急度の値が不正です。"
        )

    # 疑われる状態と判定理由の取得
    suspected = judgment.get("suspected_condition")
    reason = judgment.get("reason")

    if suspected is not None and not isinstance(suspected, str):
        raise AIJudgmentError(
            "疑われる状態の形式が不正です。"
        )

    if not isinstance(reason, str) or not reason.strip():
        raise AIJudgmentError(
            "判定理由がありません。"
        )

    if suspected:
        reason = f"{suspected}：{reason}"

    return {
        "urgency": urgency,
        "reason": reason[:300],
    }