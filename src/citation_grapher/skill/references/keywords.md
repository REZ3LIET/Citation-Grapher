# Keyword filters

A filter is checked against each paper's **title and abstract**. Papers that do not match are dropped: they are not kept, not followed and not counted.

| Write | Meaning |
|---|---|
| `unlearning, attribution` | any of these (comma is the same as `OR`) |
| `unlearning AND llm` | both |
| `llm NOT vlm` | the first, without the second |
| `(a, b) AND (c, d)` | one from each group |
| `large language model` | this phrase; quotes are optional |
| `unlearn*` | words that start with this |

- `AND`, `OR` and `NOT` must be uppercase. `NOT` binds first, then `AND`, then `OR` and commas. Use brackets when you mix them.
- Upper and lower case do not matter. A hyphen equals a space. Plurals match (`llm` finds `LLMs`).
- Only whole words match: `llm` does not find `illmatic`.

## Writing a good filter

- Put each idea in its own group and join the groups with `AND`.
- In a group, list the variants authors use: `(llm, large language model, language model)`.
- One group gives a broad graph, two a focused one. More than three usually drops relevant papers.
- Use `NOT` sparingly. It also drops papers that only mention the word in passing.

## Other names

Authors use different names for one thing. `validate` and the report offer usual ones for language models: reasoning model, LRM, foundation model, vision language model, VLM, multimodal language model, MLLM. Not all fit every topic. Other fields need your own knowledge and the abstracts of the rejected papers.

## Filters and OpenAlex

For papers with very many citing papers, the filter is also sent to OpenAlex. `NOT` is left out of that question, and a term with `*` needs at least three letters before it (`self-a*` is searched as `self`). The tool checks every paper itself, so this changes only how many papers are looked at.

## Testing a filter

```
citation-grapher validate "(unlearning) AND (llm, language model)" --papers seeds.json my-list.csv
```

This shows how many of these papers pass, which fail, and what each keyword group stops. Groups that stop many papers on their own (`stops_alone`) are too narrow. A seeds file that `resolve` wrote needs no requests. In a list, a title without an ID costs one search.

After a search, `citation-grapher papers --rejected` shows first the papers that lack only one group. With `--abstracts`, it shows the words that their authors used instead.

## Papers without an abstract

A paper with no abstract, or with fewer than 20 words, is looked up in arXiv and Semantic Scholar. If there is still none, it is kept only if its title alone matches. Otherwise it goes to a separate list (`citation-grapher papers --unchecked`, `unchecked.csv`): not in the graph, not counted, and not followed. `run --include-unchecked` keeps such papers in the graph and follows them. Seeds are always kept.
