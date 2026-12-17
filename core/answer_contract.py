"""Build control identities locally; the model never supplies executable selectors."""

import json
from collections import OrderedDict

from parsel import Selector


class AnswerValidationError(ValueError):
    pass


def _quoted(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\a ').replace('\r', '\\d ') + '"'


def control_selector(tag, attributes):
    return tag + "".join("[" + key + "=" + _quoted(value) + "]" for key, value in attributes.items())


def parse_controls(html):
    groups = OrderedDict()
    document = Selector(text=html)
    if document.css("select[qid], [contenteditable='true'][qid]"):
        raise AnswerValidationError("发现尚未适配的下拉或富文本题目控件，未开始填写。")
    for node in document.css("input[qid], textarea[qid]"):
        attrs = node.attrib
        if "disabled" in attrs:
            continue
        tag = node.root.tag
        input_type = attrs.get("type", "text").lower()
        kind = "write" if tag == "textarea" else "select" if input_type == "radio" else "multi" if input_type == "checkbox" else "input"
        if tag == "input" and input_type not in {"radio", "checkbox", "text", "number", ""}:
            continue
        identity = {"qid": attrs["qid"]}
        if "qsubindex" in attrs:
            identity["qsubindex"] = attrs["qsubindex"]
        key = (identity["qid"], identity.get("qsubindex"), kind)
        if key not in groups:
            groups[key] = {"id": "q" + str(len(groups) + 1), "qid": identity["qid"],
                           "qsubindex": identity.get("qsubindex", "1"), "type": kind,
                           "selector": control_selector(tag, identity), "options": []}
        item = groups[key]
        if kind in {"select", "multi"}:
            value = attrs.get("value")
            if value is None or any(o["value"] == value for o in item["options"]):
                raise AnswerValidationError("题目选项标识不唯一，不能可靠建立答案映射。")
            item["options"].append({"value": value, "css": control_selector(tag, dict(identity, value=value))})
        elif item.get("control_seen"):
            raise AnswerValidationError("多个输入框共用题目标识，需先适配该题型。")
        else:
            item["control_seen"] = True
    if not groups:
        raise AnswerValidationError("没有识别到带题目标识的控件，请确认已加载答题页面。")
    return list(groups.values())


def model_contract(controls):
    return [{"id": c["id"], "qid": c["qid"], "qsubindex": c["qsubindex"], "type": c["type"],
             **({"option_values": [o["value"] for o in c["options"]]} if c["options"] else {})}
            for c in controls]


def normalize_answers(result, controls):
    if not isinstance(result, dict) or not isinstance(result.get("answers"), list):
        raise AnswerValidationError("模型未返回约定的 answers 列表。")
    received = {}
    for item in result["answers"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise AnswerValidationError("模型返回的题目标识无效。")
        if item["id"] in received:
            raise AnswerValidationError("模型重复返回同一道题，未开始填写。")
        received[item["id"]] = item.get("value")
    if set(received) != {c["id"] for c in controls}:
        raise AnswerValidationError("模型返回的题号与页面不一致或存在漏题，未开始填写。")
    answers = []
    for control in controls:
        value = received[control["id"]]
        out = {"qid": control["qid"], "qsubindex": control["qsubindex"], "type": control["type"], "control_id": control["id"]}
        if control["type"] in {"select", "multi"}:
            choices = value if control["type"] == "multi" else [value]
            if not isinstance(choices, list) or not choices or any(not isinstance(v, (str, int)) or isinstance(v, bool) for v in choices):
                raise AnswerValidationError("模型返回了无效的选择题答案。")
            options = {o["value"]: o["css"] for o in control["options"]}
            choices = [str(v) for v in choices]
            if len(set(choices)) != len(choices) or any(v not in options for v in choices):
                raise AnswerValidationError("选择题答案超出页面选项范围。")
            out.update(ans=choices if control["type"] == "multi" else choices[0],
                       css=[options[v] for v in choices] if control["type"] == "multi" else options[choices[0]],
                       group_css=control["selector"])
        else:
            if not isinstance(value, str) or not value.strip():
                raise AnswerValidationError("存在空白或无效的填空/写作答案，未开始填写。")
            out.update(ans=value, css=control["selector"])
        answers.append(out)
    return {"ans": answers}


def answer_prompt(html, transcript, controls):
    schema = model_contract(controls)
    return json.dumps({"controls": schema, "page_html": html, "listening_transcript": transcript}, ensure_ascii=False)
