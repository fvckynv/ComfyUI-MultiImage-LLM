# Multi-Image LLM for ComfyUI

Five small nodes that let a **local LLM work with images** inside ComfyUI: send it
as many reference images as you like — each at its own resolution — and get text
back. Prompt rewriting, captioning, describing, planning: the nodes do not care,
and nothing is hard-wired to one model.

![The five nodes wired: Multi Image Loader → LLM Chat → PE Hint Resolve → Qwen 2.1 Multi-Ref Encode](images/example-workflow.png)

- Any OpenAI-compatible endpoint: LM Studio, Ollama, llama.cpp, OpenRouter, OpenAI
- Images go out **unresized**, and any number of them
- Optional persistent conversation context
- No extra dependencies — only what ComfyUI already ships

## The nodes

| Node | Class | What it does |
|---|---|---|
| **LLM Chat** | `LLMChat` | Sends your prompt plus every image from `images_pipe` to the endpoint. System prompt comes from `prompts/*.txt` or your LM Studio presets. Optional saved conversation (`context_mode = session`). |
| **Multi Image Loader** | `MultiImageLoader` | Drag & drop up to 16 images. `images_pipe` carries them all, each at its own size. |
| **LM Studio Load Model** | `LMStudioLoadModel` | Sets context length, flash attention, KV offload and batch sizes through LM Studio's API — and refuses a load that would not leave VRAM for the diffusion model. |
| **PE Hint Resolve** | `PEHintResolve` | Turns a JSON answer into a prompt plus exact pixel size. |
| **Qwen Image 2.1 Multi-Ref Encode** | `QwenImage21MultiRefEncode` | Feeds any number of references — including none — to Qwen-Image 2.1. |

All five live under the **`LLM`** category.

<img src="images/llm-chat.png" width="300" alt="The LLM Chat node — the optional context widgets sit at the bottom">

## Install

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/fvckynv/ComfyUI-MultiImage-LLM.git
```

Restart ComfyUI. There is no `pip install` step — the only imports are `requests`,
`numpy`, `Pillow` and `torch`, all of which ComfyUI ships.

## Quick start

1. Drag images into **Multi Image Loader**.
2. Wire its `images_pipe` into **LLM Chat**, pick a system prompt, write your question.
3. Read the answer off the node — it prints its status and the answer, so **nothing
   has to be wired** for you to see it. Link `text` downstream when you do need it.
4. Optional: **PE Hint Resolve** for `{prompt, wh_ratio}` answers, and
   **Qwen Image 2.1 Multi-Ref Encode** to generate from the same references.

The workflow in [`example_workflows/`](example_workflows/qwen_image_2_1_edit_with_pe.json)
is a complete Qwen-Image 2.1 editing graph using all five nodes — drag it onto the
canvas. Start LM Studio's server and swap the model loaders for files you have.

## Conversation context (optional)

Default is one stateless exchange: same input, same answer. `context_mode = session`
turns the node into a conversation:

| Input | Default | What it does |
|---|---|---|
| `context_mode` | `off` | `session` replays the last exchanges and records this one. |
| `session_name` | `default` | Names the conversation; different names never mix. |
| `context_turns` | 4 | How many previous exchanges to replay. |
| `context_reset` | off | Clear the session before asking, so this run starts empty. |

History is one JSON file per session at
`ComfyUI/user/multiimage_llm/sessions/<name>.json`, written after the answer
arrives. Only text is remembered — images from earlier turns are noted, not
re-sent. Delete the file to forget everything.

## Prompt presets

The `system_prompt` dropdown lists the `.txt` files in `prompts/` plus every LM
Studio preset that carries a system prompt (marked `[LM]`). Drop your own `.txt`
in and restart. `(custom)` falls back to the text box, which also works as a link.

## Requirements

ComfyUI 0.3.40 or newer. `LLMChat` works with anything that speaks
`/v1/chat/completions`; `LMStudioLoadModel` is the only LM Studio-specific node.

Deeper notes — VRAM budget math, the LM Studio load parameters, JSON repair
behaviour, the language files and the prompt contracts — are in
[docs/details.md](docs/details.md).

## Licence

MIT for everything except `prompts/`, which carries the Qwen Research Licence
(non-commercial). See [`prompts/LICENSE-NOTICE.md`](prompts/LICENSE-NOTICE.md).
