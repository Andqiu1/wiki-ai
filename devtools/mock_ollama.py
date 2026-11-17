"""
A fake Ollama with the real API shapes (/api/version, tags, show, create, pull, generate, chat with tool
calling and thinking), scripted to behave like the DeepSeek-R1 models did in practice. Usage:

    python devtools/mock_ollama.py [PORT]          (default 11434)

How it behaves is set with environment variables:
  MOCK_MODELS=a,b               installed models (default deepseek-r1:8b)
  MOCK_VERSION=0.33.5           reported Ollama version
  MOCK_STOCK_TOOLS=1            stock models report the "tools" capability (newer Ollama running the model's own
                                chat template); otherwise they don't, and the app makes a deepseek-r1-wiki copy
  MOCK_CREATE_FAIL=1            /api/create fails (old Ollama): the app falls back to tools described in the prompt
  MOCK_REJECT_TOOLS=1           /api/chat refuses any request with tools ("does not support tools")
  MOCK_SILENT_AFTER_TOOLS=1     replies with nothing at all once a request holds tool messages (DeepSeek-R1 on its
                                own chat template, seen in 2.5.0)
  MOCK_OPENTHINK=1              reasoning arrives in the content with only a closing </think> (llama-server style)
  MOCK_NEVER_TOOLS=1            the model never makes a native tool call
  MOCK_LOG=path                 every request is appended here as JSON lines

Words in the question pick a scripted behaviour:
  TEXTCALL     tool calls written as <tool_call> text instead of native calls
  PLANJSON     a plan with calls in ```json blocks and a made-up answer (deepseek-r1:14b, 2.4.3)
  EMUPLAN      numbered plan, "Tool Calls:" list with labelled ```json blocks, "Answer:" heading (14b, 2.5.0)
  SECTIONLINK  an answer citing [[Ada Lovelace#Work]] and a missing article
  STUBBORN     answers from memory without any lookups
  SKIP         answers at once
  LOOP         keeps searching until it runs out of lookups
  NOCLOSE / DOUBLE   (with MOCK_OPENTHINK) never closes its thinking / closes it twice
Anything else: search, read, then answer about Ada Lovelace and Bernoulli numbers.
"""
import json, os, re, sys, tempfile, time
from flask import Flask, Response, request, jsonify

app = Flask(__name__)
VERSION = os.environ.get("MOCK_VERSION", "0.33.5")
LOG = os.environ.get("MOCK_LOG") or os.path.join(tempfile.gettempdir(), "wikiai-mock-ollama.jsonl")
STOCK_CAPS = ["completion", "thinking"] + (["tools"] if os.environ.get("MOCK_STOCK_TOOLS") else [])
MODELS = {m: {"template": "stock", "caps": list(STOCK_CAPS)}
          for m in os.environ.get("MOCK_MODELS", "deepseek-r1:8b").split(",") if m}


def log(kind, body):
    with open(LOG, "a") as f:
        f.write(json.dumps({"kind": kind, "body": body}) + "\n")


@app.get("/api/version")
def version():
    return jsonify(version=VERSION)


@app.get("/api/tags")
def tags():
    return jsonify(models=[{"name": m} for m in MODELS])


@app.post("/api/show")
def show():
    m = request.get_json()["model"]
    if m not in MODELS:
        return jsonify(error="not found"), 404
    return jsonify(template=MODELS[m]["template"], capabilities=MODELS[m]["caps"])


@app.post("/api/create")
def create():
    body = request.get_json()
    log("create", body)
    if os.environ.get("MOCK_CREATE_FAIL"):
        return jsonify(error="create is not supported here"), 500
    if body.get("from") not in MODELS:
        return jsonify(error="base not found"), 404
    caps = ["completion", "thinking"] + (["tools"] if "{{- if .ToolCalls }}<tool_call>" in body.get("template", "") or ".ToolCalls" in body.get("template", "") else [])
    MODELS[body["model"]] = {"template": body["template"], "caps": caps}
    return jsonify(status="success")


@app.post("/api/pull")
def pull():
    name = request.get_json()["model"]
    def gen():
        yield json.dumps({"status": "pulling manifest"}) + "\n"
        total = 5_200_000_000
        for i in range(0, 11):
            yield json.dumps({"status": "pulling 6e4c38e1172f", "total": total, "completed": total * i // 10}) + "\n"
            time.sleep(0.15)
        MODELS[name] = {"template": "stock", "caps": ["completion", "thinking"]}
        yield json.dumps({"status": "success"}) + "\n"
    return Response(gen(), mimetype="application/x-ndjson")


def plan(body):
    """Decide what the 'model' does next. Returns (thinking, content, tool_calls)."""
    msgs = body["messages"]
    if os.environ.get("MOCK_NEVER_TOOLS"):
        got = [re.sub(r"\s+", " ", m["content"])[:60] for m in msgs
               if m["role"] == "tool" or m["content"].startswith("<tool_response>")]
        return "I'll just answer.", "ANSWER WITHOUT TOOLS. Context I was given: " + (" | ".join(got) or "nothing"), []
    native = bool(body.get("tools"))
    question = [m["content"] for m in msgs if m["role"] == "user" and not m["content"].startswith(("<tool_response>", "Before answering", "You have used"))][-1]
    last = msgs[-1]["content"]
    n_results = sum(1 for m in msgs if m["role"] == "tool" or (m["role"] == "user" and m["content"].startswith("<tool_response>")))

    def call(name, args):
        if native and "TEXTCALL" not in question:
            return "", [{"function": {"name": name, "arguments": args}}]
        return "<tool_call>\n" + json.dumps({"name": name, "arguments": args}) + "\n</tool_call>", []

    answer = ("**Ada Lovelace** published an algorithm for *Bernoulli numbers* in 1843 [[Ada Lovelace]], "
              "for [[Analytical Engine|Babbage's engine]].\n\n- Born 10 December 1815\n- Died 1852\n\nSee also [[Nonexistent Page]].")
    if "SECTIONLINK" in question:
        return "Linking a section.", "Her notes are in [[Ada Lovelace#Work]]; see also [[Nonexistent Page]].", []
    if "EMUPLAN" in question:  # deepseek-r1:14b on a stock template: plans, labelled json blocks, a made-up answer
        if n_results == 0:
            return "Now, let's proceed to the step-by-step tool calls.", (
                "To answer the question about Ada Lovelace, I will use the following structured approach:\n\n"
                "1. **Search for relevant articles**: I will use the search_wikipedia tool with the query \"Ada Lovelace\".\n\n"
                "2. **Read the articles**: I will read the articles returned by the search using the read_article tool.\n\n"
                "**Tool Calls:**\n\n1. **search_wikipedia**:\n```json\n"
                '{"name": "search_wikipedia", "arguments": {"query": "Ada Lovelace"}}\n```\n\n'
                "2. **read_article**:\n```json\n" '{"name": "read_article", "arguments": {"title": "Ada (bird)"}}\n```\n\n'
                "**Answer:**\n\nAda Lovelace invented the telephone. See [[Ada (bird)]]."), []
        if n_results == 1:
            return "The search worked.", (
                "Next, I will read the main article.\n\n1. **read_article**:\n```json\n"
                '{"name": "read_article", "arguments": {"title": "Ada Lovelace"}}\n```'), []
        return "I have what I need.", (
            "To present the answer, I will use the search_wikipedia results and the article I read.\n\n"
            "**Answer:**\n\n" + answer), []
    if "PLANJSON" in question:  # how deepseek-r1:14b behaves on Ollama's stock template
        if n_results == 0:
            return "From the articles, I gather...", (
                "I'll help you. Let me search first.\n\n**Step 1: Search**\n```json\n"
                '{"name": "search_wikipedia", "arguments": {"query": "Ada Lovelace"}}\n```\n\n'
                "**Step 2: Read**\n```json\n" '{"name": "read_article", "arguments": {"title": "Ada Lovelace"}}\n```\n\n'
                "Based on the articles, Ada Lovelace invented the telephone [[Ada Lovelace]]."), []
        if n_results == 1:
            return "Now read.", '```json\n{"name": "read_article", "arguments": {"title": "Ada Lovelace"}}\n```', []
        return "Real results.", answer, []
    if "STUBBORN" in question:
        return "I know this already.", "From memory: Ada Lovelace was a mathematician.", []
    if "SKIP" in question:
        if n_results == 0 and "call search_wikipedia now" not in last:
            return "I can answer directly.", "Ada Lovelace was a mathematician (from memory).", []
        if n_results == 0:
            c, t = call("search_wikipedia", {"query": "What did Ada Lovelace publish?"})
            return "Fine, I'll search.", c, t
        if "read the most relevant article" in last:
            c, t = call("read_article", {"title": "ada lovelace", "section": "Work"})
            return "Reading.", c, t
        if n_results == 1:
            return "Snippet is enough.", "She published notes in 1843 [[Ada Lovelace]].", []
        return "Done.", answer, []
    if "LOOP" in question:
        if not native and "used all your tool calls" not in last and n_results < 10:
            c, t = call("search_wikipedia", {"query": f"engine {n_results}"})
            return "More.", c, t
        if native:
            c, t = call("search_wikipedia", {"query": f"engine {n_results}"})
            return "More.", c, t
        return "Out of calls.", "I ran out of tool calls, but [[Ada Lovelace]] covers it.", []
    if n_results == 0:
        c, t = call("search_wikipedia", {"query": "Ada Lovelace Bernoulli"})
        return "The user asks about Ada and Bernoulli numbers. I'll search the offline Wikipedia.", c, t
    if n_results == 1:
        c, t = call("read_article", {"title": "Ada Lovelace"})
        return "The first result is the article I need.", c, t
    if n_results == 2:
        c, t = call("read_article", {"title": "Ada Lovelace", "section": "Biography"})
        return "Let me check the Biography section too.", c, t
    return "I have enough to answer.", answer, []


def tokens(s):
    return re.findall(r"\S+\s*|\s+", s)


@app.post("/api/generate")
def generate():
    body = request.get_json()
    log("generate", body)
    return jsonify(model=body.get("model"), done=True, done_reason="unload" if body.get("keep_alive") == 0 else "stop")


@app.post("/api/chat")
def chat():
    body = request.get_json()
    log("chat", body)
    m = body["model"]
    if m not in MODELS:
        return jsonify(error=f"model '{m}' not found"), 404
    if body.get("tools") and ("tools" not in MODELS[m]["caps"] or os.environ.get("MOCK_REJECT_TOOLS")):
        return jsonify(error=f'registry.ollama.ai/library/{m} does not support tools'), 400
    if os.environ.get("MOCK_SILENT_AFTER_TOOLS") and any(
            x["role"] == "tool" or x.get("tool_calls") for x in body["messages"]):
        # like DeepSeek-R1 on its own chat template: handed tool messages, it says nothing at all
        return Response(json.dumps({"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop"}) + "\n",
                        mimetype="application/x-ndjson")
    if "LOOP" in json.dumps(body["messages"][1:2]) and not body.get("tools") and any(
            x["role"] == "tool" for x in body["messages"]):
        thinking, content, calls = "Out of calls.", "I ran out of tool calls, but [[Ada Lovelace]] covers it.", []
    else:
        thinking, content, calls = plan(body)

    openthink = os.environ.get("MOCK_OPENTHINK")
    qtext = json.dumps(body["messages"][-1]["content"]) + json.dumps([m["content"] for m in body["messages"] if m["role"] == "user"])
    if openthink:
        # like Ollama running DeepSeek's own template: reasoning in the content, no opening tag
        if "NOCLOSE" in qtext:
            stream_text = content
        elif "DOUBLE" in qtext:
            stream_text = "</think>\n\n</think>\n\n" + content
        else:
            stream_text = thinking + " Let me look through the tool outputs.\n</think>\n\n" + content

        def gen():
            for t in tokens(stream_text):
                yield json.dumps({"message": {"role": "assistant", "content": t}, "done": False}) + "\n"
                time.sleep(0.004)
            if calls:
                yield json.dumps({"message": {"role": "assistant", "content": "", "tool_calls": calls}, "done": False}) + "\n"
            yield json.dumps({"message": {"role": "assistant", "content": ""}, "done": True}) + "\n"
        return Response(gen(), mimetype="application/x-ndjson")

    def gen():
        for t in tokens(thinking):
            yield json.dumps({"message": {"role": "assistant", "content": "", "thinking": t}, "done": False}) + "\n"
            time.sleep(0.003)
        for t in tokens(content):
            yield json.dumps({"message": {"role": "assistant", "content": t}, "done": False}) + "\n"
            time.sleep(0.006)
        if calls:
            yield json.dumps({"message": {"role": "assistant", "content": "", "tool_calls": calls}, "done": False}) + "\n"
        yield json.dumps({"message": {"role": "assistant", "content": ""}, "done": True}) + "\n"
    return Response(gen(), mimetype="application/x-ndjson")


if __name__ == "__main__":
    app.run(port=int(sys.argv[1]) if len(sys.argv) > 1 else 11434, threaded=True)
