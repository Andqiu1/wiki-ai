# Test and scoring results

All runs here were done on a Mac: the "second Mac" in CLAUDE.md, a MacBook Pro (13-inch, M1, 2020,
`MacBookPro17,1`) with 16 GB of memory, macOS 26.5.1, Ollama 0.40.16 (Qwen 3.5 on its MLX runner, DeepSeek on
llama.cpp), Python 3.12, and Wikipedia `wikipedia_en_all_nopic_2026-06.zim`. None were run on Windows.
Local paths are replaced with `<scratch>`, `<tmp>` or `~`.

`.txt` files are the console output, `.json` files the full results of `devtools/eval.py` (every answer, the
lookups, token counts and timings). "made-up facts" counts answers with numbers found in nothing the model was
given and citations whose sentence matches no passage of the cited article (added 2026-11-27; the earlier runs
don't have it, and before 2026-11-29 a line of links only also counted as unbacked).

| File | Code | Models | Result |
|---|---|---|---|
| 2026-11-26_v2.7.0_qwen3.5-9b_20-new-questions | 2.7.0 (fe2ca53) | qwen3.5:9b | 20/20, median 42.5 s |
| 2026-11-26_v2.8.0-pre_qwen3.5-9b_deepseek-r1-8b | 2.8.0 search, before its last two tweaks | qwen3.5:9b, deepseek-r1:8b | 43/43 (48 s), 41/43 (67 s) |
| 2026-11-27_v2.8.0_qwen3.5-4b_deepseek-r1-1.5b-looped | 2.8.0 without the loop stop | qwen3.5:4b, deepseek-r1:1.5b | 4B 43/43 (27 s); the 1.5B looped on question 4 for 69 minutes and the run was stopped |
| 2026-11-27_v2.8.0_deepseek-r1-1.5b_loop-stop | 2.8.0 with the loop stop | deepseek-r1:1.5b | 30/43 (21 s), two loops stopped after 12-14 s |
| 2026-11-28_v2.8.0_deepseek-r1-1.5b_base | 6858f3e | deepseek-r1:1.5b | 28/43, 14/38 citations unbacked |
| 2026-11-28_facts-first_deepseek-r1-1.5b | "find the facts first" | deepseek-r1:1.5b | 30/43, 8/41 citations unbacked |
| 2026-11-28_v2.8.0_deepseek-r1-8b_base | 6858f3e | deepseek-r1:8b | 42/43 (74 s), 27/68 citations unbacked |
| 2026-11-28_facts-first_qwen3.5-4b_deepseek-r1-8b | "find the facts first" | qwen3.5:4b, deepseek-r1:8b | 4B 41/43 (both misses fixed since: a correct refusal the check missed, an Ollama "EOF"); 8B 41/43 (81 s), 18/61 unbacked |
| 2026-11-29_retrieval-check_v2.8.0 | 2.8.1 search (same as 2.8.0) | none (`retrieval_check.py`) | answer in the first three results 27/42, in the app's lookups 41/42 |
| 2026-11-29_retrieval-check_phrase-bonus-rejected | a phrase bonus, taken out | none | 26/42 and 38/42: worse |
| 2026-11-29_pytest | 2.8.1 | none | 256 passed |
| 2026-11-29_e2e_check | 2.8.1 | mock Ollama | ALL OK |
| 2026-12-16_retrieval-check_rerank (MacBook Air M5, maxi 2026-08) | answer kind + rerank by meaning (nomic-embed-text), kept | none | top 3: 31/42, 42/53, 25/34 before; 32/42, 46/53, 30/34 after; 776 generated questions: right article read 660 before, 683 after; no answer lost |

Earlier scoring (2.6.0 and 2.7.0 on 23 questions, 2026-11-20) is summarized in CLAUDE.md under "Scoring"; its
files weren't kept.

To add a run: `.venv/bin/python devtools/eval.py --model <model> --out devtools/results/<date>_<code>_<model>.json
> devtools/results/<date>_<code>_<model>.txt`, then remove local paths and add a row here.
