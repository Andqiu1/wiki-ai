"""
Render a recorded request (from devtools/dump_requests.py) through a model's own Jinja chat template, the way
newer Ollama (llama-server) does, to see exactly what the model is given. Usage:

    python devtools/render_with_template.py TEMPLATE.jinja REQUEST.json

DeepSeek-R1's template is in llama.cpp's repository at models/templates/deepseek-ai-DeepSeek-R1-Distill-Qwen-32B.jinja
(the same one ships inside the GGUF as tokenizer.chat_template). Needs: pip install jinja2
"""
import json
import re
import sys

import jinja2

template = jinja2.Environment().from_string(open(sys.argv[1], encoding="utf-8").read())
request = json.load(open(sys.argv[2], encoding="utf-8"))
for m in request["messages"]:  # the Jinja templates expect arguments as a JSON string
    for tc in m.get("tool_calls") or []:
        tc.setdefault("type", "function")
        if isinstance(tc["function"].get("arguments"), dict):
            tc["function"]["arguments"] = json.dumps(tc["function"]["arguments"])
text = template.render(messages=request["messages"], tools=request.get("tools") or None, bos_token="<BOS>",
                       add_generation_prompt=True)
print(re.sub(r"(<BOS>).*?(<｜User｜>)", r"\1[system prompt]\2", text, count=1, flags=re.S))
