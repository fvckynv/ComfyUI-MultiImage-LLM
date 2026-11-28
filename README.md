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

## One loader, any number of references

The **Multi Image Loader** is the part that changes how you work. Drop up to 16
images into it and one `images_pipe` wire hands **all of them — each at its own
resolution — to `LLM Chat`, the hint resolver and `Qwen Image 2.1 Multi-Ref
Encode` at once**. One node, one wire, any count from zero to sixteen.

And you never rebuild the graph to change *which* references take part:

| Gesture | What it does |
|---|---|
| **Click** a thumbnail | mute / unmute it. The image stays visible but greyed out with a `屏蔽` badge, and is skipped — `<image1>`, `<image2>` … renumber over the enabled ones |
| **Double-click** | preview it full size |
| Drag a thumbnail | reorder; the pipe follows the new order |
| `清空` | drop them all |

Compare that with the usual route: a batch forces every image to one size, a list
runs the node once per image, and one `Load Image` per reference means adding
nodes and rewiring the encoder for every combination you want to try. Here you
tick references on and off in place.

## The nodes

| Node | Class | What it does |
|---|---|---|
| **LLM Chat** | `LLMChat` | Sends your prompt plus every image from `images_pipe` to the endpoint. System prompt comes from `prompts/*.txt` or your LM Studio presets. Optional saved conversation (`context_mode = session`). |
| **Multi Image Loader** | `MultiImageLoader` | Drag & drop up to 16 images. Click a thumbnail to mute it, double-click to preview, drag to reorder — and `images_pipe` carries every enabled image, each at its own size. |
| **LM Studio Load Model** | `LMStudioLoadModel` | Sets context length, flash attention, KV offload and batch sizes through LM Studio's API — and refuses a load that would not leave VRAM for the diffusion model. |
| **PE Hint Resolve** | `PEHintResolve` | The PE models answer with a JSON hint, not text. This turns that hint into a prompt plus an exact pixel size. |
| **Qwen Image 2.1 Multi-Ref Encode** | `QwenImage21MultiRefEncode` | One `images_pipe` becomes any number of reference sockets on ComfyUI's own Qwen encoder — including zero, which is text-to-image. |

All five live under the **`LLM`** category.

<img src="images/llm-chat.png" width="300" alt="The LLM Chat node — the optional context widgets sit at the bottom">

## The PE models answer in JSON, not text

A **Qwen-Image 2.1 prompt-enhancer (PE)** model does not return a prompt. It
returns a hint:

```json
{"rewritten_prompt": "a young woman in a red coat, ...", "wh_ratio": "16:9", "ratio_follow": "<image1>"}
```

`wh_ratio` and `ratio_follow` are alternatives — `ratio_follow` names a reference
image and wins when both appear, because it gives an exact pixel size instead of
one derived from a megapixel budget. Diffusion wants plain text plus a size, so
**PE Hint Resolve** sits in between:

- pulls `rewritten_prompt` out of the answer — through ` ```json ` fences, prose
  around it, trailing commas and single-quoted keys — and names the repair it used
  in `report`
- turns `wh_ratio` into `width` / `height` at your megapixel budget (1 MP is
  1024×1024; each side snaps to a multiple of 8)
- with `ratio_follow: "<image1>"`, measures that reference from the same
  `images_pipe` to get its real size — no second image connection
- when no size can be determined it returns `0×0` and says why in `report`
  instead of failing the run, since a workflow may take its size elsewhere

Outputs: `prompt`, `width`, `height`, `report`. The prompt is what the encoder
wants; `width` / `height` drive an `EmptyLatentImage`.

## References without rewiring

ComfyUI's own `TextEncodeQwenImage21` gives every reference its own socket, so a
second reference is a second wire and a third is a third. **Qwen Image 2.1
Multi-Ref Encode** takes the whole `images_pipe` instead and forwards it to
ComfyUI's encoder, so the wiring is identical whether you feed it one reference
or sixteen.

Two details worth knowing:

- **Zero references is a mode, not an error.** With an empty pipe it takes the
  text-only path and returns a `resolution × resolution` latent — that is
  text-to-image. The first published version wrongly refused it.
- `resolution` (default 1024) is the *reference* budget: each reference is resized
  to about `resolution²` pixels, preserving its aspect ratio. Set `0` to keep
  every reference at its own size, rounded to 32.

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

A preset whose text is a copy of a bundled contract is hidden from the list, so
the same prompt never appears twice under two names.

## Requirements

ComfyUI 0.3.40 or newer. `LLMChat` works with anything that speaks
`/v1/chat/completions`; `LMStudioLoadModel` is the only LM Studio-specific node.

Deeper notes — VRAM budget math, the LM Studio load parameters, JSON repair
behaviour, the language files and the prompt contracts — are in
[docs/details.md](docs/details.md).

## Licence

MIT for everything except `prompts/`, which carries the Qwen Research Licence
(non-commercial). See [`prompts/LICENSE-NOTICE.md`](prompts/LICENSE-NOTICE.md).
