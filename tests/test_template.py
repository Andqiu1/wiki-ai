"""Static checks on the chat template the app gives its tool-enabled copy of DeepSeek.

Ollama finds the tool-call tag as the first text inside {{ if .ToolCalls }}, finds the thinking tags in the
template text, and starts its thinking parser inside the thinking when the prompt ends with <think>. These
checks keep the template in the shape those rules rely on. (It was also rendered and parsed with Ollama's own
Go code during development.)
"""

import re

from wikiai import ollama
from wikiai.paths import PACKAGE_DIR

T = (PACKAGE_DIR / "deepseek_tools.gotmpl").read_text("utf-8")


def test_tool_calls_are_tagged_like_the_instructions_say():
    assert re.search(r"\{\{-? if \.ToolCalls \}\}<tool_call>", T)
    assert "<tool_call>\n{\"name\": <function-name>, \"arguments\": <args-json-object>}\n</tool_call>" in T
    assert '{"name": "{{ .Function.Name }}", "arguments": {{ .Function.Arguments }}}' in T


def test_tool_results_go_back_to_the_model():
    assert 'eq .Role "tool"' in T and "<tool_response>" in T and "</tool_response>" in T


def test_thinking_is_opened_for_the_model_when_requested():
    tail = T[T.rindex('(ne .Role "assistant") $last'):]
    assert "(not $.Think) }}<think>\n\n</think>" in tail      # thinking off: an empty thought
    assert "{{ else }}<think>\n{{ end }}" in tail              # thinking on: the prompt ends inside <think>


def test_deepseek_special_tokens():
    for token in ("<｜User｜>", "<｜Assistant｜>", "<｜end▁of▁sentence｜>"):
        assert token in T


def test_sent_template_has_no_trailing_whitespace():
    assert ollama.TOOL_TEMPLATE == T.strip() and not T.endswith("\n")
