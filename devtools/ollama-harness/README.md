# Ollama template harness

Two tiny Go programs that run the app's chat template (`wikiai/deepseek_tools.gotmpl`) through Ollama's own Go
code, so changes to the template can be checked without a model:

- `wikiharness`: parses the template the way Ollama does and prints what Ollama infers from it: the variables
  it uses, whether it reports the "tools" capability, the thinking tags, the tool-call tag (the first text inside
  `{{ if .ToolCalls }}`), whether a tool round trip works, the rendered prompt with thinking on and off (and how
  it ends), and how Ollama's thinking parser and tool-call parser split sample model outputs (one call, two calls
  in one block, text before a call, a forced-open `<think>`).
- `wikiprompt`: renders one recorded request (from `devtools/dump_requests.py`) through the template.

## Build

They import Ollama's packages, so they're built inside a checkout of the Ollama source:

```bash
git clone https://github.com/ollama/ollama && cd ollama
mkdir -p cmd/wikiharness cmd/wikiprompt
cp /path/to/wiki-ai/devtools/ollama-harness/wikiharness/main.go cmd/wikiharness/
cp /path/to/wiki-ai/devtools/ollama-harness/wikiprompt/main.go cmd/wikiprompt/
go build -o /tmp/wikiharness ./cmd/wikiharness
go build -o /tmp/wikiprompt ./cmd/wikiprompt
```

In a sandbox that can't download Go toolchains or reach golang.org, these worked: `GOTOOLCHAIN=local GOPROXY=direct
GOSUMDB=off GOFLAGS=-mod=mod`, lower the `go` line in go.mod to the installed Go (1.24), and add
`replace golang.org/x/crypto => github.com/golang/crypto v0.40.0` and
`replace gopkg.in/yaml.v3 => github.com/go-yaml/yaml/v3 v3.0.1` to go.mod.

## Run

```bash
/tmp/wikiharness /path/to/wiki-ai/wikiai/deepseek_tools.gotmpl
python devtools/dump_requests.py /tmp/requests
/tmp/wikiprompt /path/to/wiki-ai/wikiai/deepseek_tools.gotmpl /tmp/requests/A_native_two_calls_1.json
```

What to look for: `capability tools: true`, `tool tag: <tool_call>`, `PROMPT ENDS (think=true)` ending in
`<think>\n`, and the FORCED-OPEN lines putting the reasoning in `thinking=` and the call in `calls=`.

Note: newer Ollama (seen with 0.40.x) doesn't use Go templates for stock models; it runs llama-server with the
model's own Jinja template. For that path use `devtools/render_with_template.py` instead.
