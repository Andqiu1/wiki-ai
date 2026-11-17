package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"

	"github.com/ollama/ollama/api"
	"github.com/ollama/ollama/template"
)

func main() {
	src, _ := os.ReadFile(os.Args[1])
	tmpl, err := template.Parse(string(src))
	if err != nil {
		panic(err)
	}
	raw, _ := os.ReadFile(os.Args[2])
	var req struct {
		Messages []api.Message `json:"messages"`
		Tools    api.Tools     `json:"tools"`
	}
	if err := json.Unmarshal(raw, &req); err != nil {
		panic(err)
	}
	var b bytes.Buffer
	if err := tmpl.Execute(&b, template.Values{Messages: req.Messages, Tools: req.Tools, Think: true, IsThinkSet: true}); err != nil {
		panic(err)
	}
	fmt.Print(b.String())
}
