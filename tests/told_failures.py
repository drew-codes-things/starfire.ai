from model_failures import ANSWER_SENTENCES, MAIN_MODEL_FAILED, MAKING_SENTENCES


def answer_sentence(kind: str, model: str) -> str:
    return ANSWER_SENTENCES[kind].format(model=model)


def making_sentence(kind: str, service: str, thing: str) -> str:
    sentence = MAKING_SENTENCES[kind].format(service=service, thing=thing)
    return sentence[0].upper() + sentence[1:]


def main_model_sentence() -> str:
    return MAIN_MODEL_FAILED


def assert_nothing_made(result: str, caplog, kind: str, service: str, thing: str, original: str) -> None:
    assert result == "error: " + making_sentence(kind, service, thing)
    assert f"{service} failed: {original}" in caplog.text
