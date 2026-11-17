package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"slices"
	"strings"

	"github.com/ollama/ollama/api"
	"github.com/ollama/ollama/template"
	"github.com/ollama/ollama/thinking"
	"github.com/ollama/ollama/tools"
)

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func main() {
	src, err := os.ReadFile(os.Args[1])
	must(err)
	tmpl, err := template.Parse(string(src))
	must(err)

	vars, _ := tmpl.Vars()
	open, close := thinking.InferTags(tmpl.Template)
	raw := tmpl.String()
	fmt.Println("VARS:", vars)
	fmt.Println("capability tools:", slices.Contains(vars, "tools"))
	fmt.Println("think tags:", open, close)
	fmt.Println("tool round trip:", slices.Contains(vars, "tools") && slices.Contains(vars, "toolcalls") && strings.Contains(raw, `eq .Role "tool"`))

	var tl api.Tools
	must(json.Unmarshal([]byte(`[
	 {"type":"function","function":{"name":"search_wikipedia","description":"Full-text search of the offline Wikipedia.","parameters":{"type":"object","properties":{"query":{"type":"string","description":"keywords"}},"required":["query"]}}},
	 {"type":"function","function":{"name":"read_article","description":"Read an article.","parameters":{"type":"object","properties":{"title":{"type":"string"},"section":{"type":"string"}},"required":["title"]}}}]`), &tl))
	p := tools.NewParser(tmpl.Template, tl)
	fmt.Println("tool tag:", p.Tag())

	var tc api.ToolCall
	must(json.Unmarshal([]byte(`{"function":{"name":"search_wikipedia","arguments":{"query":"Ada Lovelace"}}}`), &tc))
	msgs := []api.Message{
		{Role: "system", Content: "You answer from an offline Wikipedia."},
		{Role: "user", Content: "Who was Ada Lovelace?"},
		{Role: "assistant", Thinking: "I should search.", ToolCalls: []api.ToolCall{tc}},
		{Role: "tool", Content: "1. Ada Lovelace: English mathematician", ToolName: "search_wikipedia"},
	}
	var thinkPrompt string
	for _, think := range []bool{true, false} {
		var b bytes.Buffer
		must(tmpl.Execute(&b, template.Values{Messages: msgs, Tools: tl, Think: think, IsThinkSet: true}))
		fmt.Printf("\n===== PROMPT (think=%v) =====\n%s\n===== END =====\n", think, b.String())
		fmt.Printf("PROMPT ENDS (think=%v): %q\n", think, b.String()[max(0, b.Len()-40):])
		if think {
			thinkPrompt = b.String()
		}
	}
	// what routes.go does: a prompt that ends with the opening tag starts the parser inside the thinking
	for _, o := range []string{
		"The user wants Ada.\n</think>\n\n<tool_call>\n{\"name\": \"search_wikipedia\", \"arguments\": {\"query\": \"Ada\"}}\n</tool_call>",
		"Plan.\n</think>\n\nAda Lovelace was a mathematician [[Ada Lovelace]].",
	} {
		tp0 := &thinking.Parser{OpeningTag: open, ClosingTag: close}
		if strings.HasSuffix(strings.TrimSpace(thinkPrompt), open) {
			tp0.AddContent(open)
		}
		pp := tools.NewParser(tmpl.Template, tl)
		var th, rest strings.Builder
		var names []string
		for i := 0; i < len(o); i += 6 {
			t, c := tp0.AddContent(o[i:min(i+6, len(o))])
			th.WriteString(t)
			cs, r := pp.Add(c)
			for _, x := range cs {
				names = append(names, x.Function.Name)
			}
			rest.WriteString(r)
		}
		fmt.Printf("FORCED-OPEN thinking=%q content=%q calls=%v\n", th.String(), rest.String()+pp.Content(), names)
	}

	// simulate streamed model output: thinking parser first, then tool parser (as routes.go does)
	out := "<think>\nThe user wants Ada. I will read the article.\n</think>\n\n<tool_call>\n{\"name\": \"read_article\", \"arguments\": {\"title\": \"Ada Lovelace\", \"section\": \"Work\"}}\n</tool_call>"
	tp := &thinking.Parser{OpeningTag: open, ClosingTag: close}
	tparser := tools.NewParser(tmpl.Template, tl)
	var gotThink, gotContent strings.Builder
	var calls []api.ToolCall
	for i := 0; i < len(out); i += 7 {
		chunk := out[i:min(i+7, len(out))]
		th, content := tp.AddContent(chunk)
		gotThink.WriteString(th)
		c, rest := tparser.Add(content)
		calls = append(calls, c...)
		gotContent.WriteString(rest)
	}
	fmt.Printf("\nPARSED thinking=%q\ncontent=%q\n", gotThink.String(), gotContent.String())
	for _, c := range calls {
		a, _ := json.Marshal(c.Function.Arguments)
		fmt.Printf("TOOL CALL: %s %s\n", c.Function.Name, a)
	}

	// more output shapes: two separate blocks, two calls in one block, text before the call
	for _, o := range []string{
		"<think>x</think><tool_call>\n{\"name\": \"search_wikipedia\", \"arguments\": {\"query\": \"A\"}}\n</tool_call>\n<tool_call>\n{\"name\": \"read_article\", \"arguments\": {\"title\": \"B\"}}\n</tool_call>",
		"<think>x</think><tool_call>\n{\"name\": \"search_wikipedia\", \"arguments\": {\"query\": \"A\"}}\n{\"name\": \"read_article\", \"arguments\": {\"title\": \"B\"}}\n</tool_call>",
		"<think>x</think>Let me look that up.\n<tool_call>\n{\"name\": \"search_wikipedia\", \"arguments\": {\"query\": \"A\"}}\n</tool_call>",
	} {
		tp3 := &thinking.Parser{OpeningTag: open, ClosingTag: close}
		pp := tools.NewParser(tmpl.Template, tl)
		var names []string
		var rest strings.Builder
		for i := 0; i < len(o); i += 5 {
			_, c := tp3.AddContent(o[i:min(i+5, len(o))])
			cs, r := pp.Add(c)
			for _, x := range cs {
				names = append(names, x.Function.Name)
			}
			rest.WriteString(r)
		}
		fmt.Printf("SHAPE calls=%v content=%q\n", names, rest.String())
	}

	// a plain final answer must pass through untouched
	tp2 := &thinking.Parser{OpeningTag: open, ClosingTag: close}
	tparser2 := tools.NewParser(tmpl.Template, tl)
	th, content := tp2.AddContent("<think>done</think>\n\nAda Lovelace was a mathematician [[Ada Lovelace]].")
	c2, rest := tparser2.Add(content)
	fmt.Printf("\nFINAL: thinking=%q content=%q calls=%d\n", th, rest+tparser2.Content(), len(c2))
}
