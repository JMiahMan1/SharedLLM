from services.common.concern_review import media_messages


def test_media_prompt_explicitly_calibrates_benign_everyday_images():
    prompt = " ".join(
        str(part.get("content", ""))
        for message in media_messages("violence", "example", "AAAA")
        for part in (message.get("content", [] ) if isinstance(message.get("content"), list) else [message])
        if isinstance(part, dict)
    ).lower()
    for example in ("swimsuit", "athletic wear", "cartoon", "video game", "toy gun", "kitchen", "bandaid", "blurry"):
        assert example in prompt
