# Details

The long version of things the [README](../README.md) only sketches.

## Wiring

```
[Multi Image Loader] ──images_pipe──┬──> [LLM Chat] ──text──> [PE Hint Resolve]
                                    │                              │
[LM Studio Load Model] ──model──────┘                              │ prompt
        ▲                                                          v
        │                                  [Qwen Multi-Ref Encode].prompt
        └── pick the model here            [Qwen Multi-Ref Encode].images_pipe
```

Three consumers share one `images_pipe`: the chat node needs the images to see
them, the hint resolver needs them to measure them, and the encoder needs them to
condition on them — one source, one order, one resolution.

`PE Hint Resolve` also takes `images_pipe`, because a hint that says
`ratio_follow: "<image1>"` needs that reference's real pixel size. Its
`width` / `height` drive an `EmptyLatentImage`.

### Two connections worth understanding

**`LM Studio Load Model.model` → `LLM Chat.model`**

Right-click the chat node's `model` box → *Convert widget to input*, then link.
The link is what makes the load step run **before** the request — it carries a
model *key*, not the load parameters. Those are applied by the native API call
the load node makes. Skip the link and LM Studio will just-in-time load the model
with whatever configuration it happens to have stored, silently ignoring what you
set. A node whose output nothing consumes is never executed at all, so an
unlinked load node does nothing.

**`Multi Image Loader.images_pipe` → all three consumers**

This is the part a plain batch cannot do. A batch is a `[B, H, W, C]` tensor with
**one height and width for the whole batch**, so stacking forces every image to a
single size and squashes the rest — which is why ComfyUI's own `Batch Images`
resizes to the first image. A plain ComfyUI list is no better: a node without
`INPUT_IS_LIST` then runs **once per image**. `images_pipe` carries the whole set
as one opaque value, so every image arrives at its own resolution in a single call.

Muting is a frontend concept only: a muted thumbnail is stored as
`{"name": ..., "off": true}` in the node's hidden `files` widget, and the loader
skips it while building `images_pipe`. Because `<imageN>` numbering is assigned
over the **enabled** images, muting one in the middle renumbers the rest — a
prompt that says `<image2>` keeps pointing at the second visible image, not the
second file on disk.

## VRAM: budget, load, evict

A prompt enhancer and the diffusion model often will not both fit — a Q4 PE model
with its projector and a 16K cache is ~7.9 GB, and a bf16 Qwen-Image 2.1 DiT is
~13 GB. Two nodes bracket that problem.

### The budget gate

LM Studio will happily load the prompt enhancer, and *then* the diffusion model
has nowhere to go. Nothing errors — the run just gets slow, or the DiT falls back
to system memory. LM Studio cannot know what your diffusion model needs next, so
the load node takes a number:

```
LM Studio Load Model ▸ VRAM Budget (GiB) = 11
```

Above `0`, the node asks LM Studio's own resource estimator what the configuration
would cost (`lms load --estimate-only`) **before touching anything**, and refuses
to load when it overshoots — before unloading anything, so a refusal leaves the
machine exactly as it was.

```
📊 预计占显存 7.86 GiB
❌ 估算需要 7.86 GiB，超过预算 2.00 GiB，已阻止加载。
   当前 context_length=16384，parallel=1。
```

The estimator is the one thing the HTTP API cannot do, which is why it comes from
the `lms` CLI. Real numbers from a Q4_K_M PE model:

| context | estimated GPU memory |
|---|---|
| 16 384 | 7.86 GiB |
| 32 768 | 8.71 GiB |

Default is `0`, which skips the estimate entirely.

### Loading and evicting

- **`LM Studio Load Model`** decides what the model occupies while it runs, and
  its `unload_other_models` clears the decks before loading.
- **`LLM Chat`'s `unload_after`** frees it again once the answer is in — the
  moment that matters, because the sampling graph allocates afterwards. `this`
  evicts the model just used, `all` evicts everything. Default is `off`.

Eviction goes through LM Studio's native API and the instances are read back
afterwards: LM Studio frees VRAM asynchronously, so "requested" is not the same
as "gone", and the node reports which of the two happened.

### What the load node can and cannot set

`/api/v1/models/load` validates strictly — an unknown key is a 400
`unrecognized_keys`, not a warning. For a llama.cpp GGUF it accepts exactly
fourteen keys, seven of which this pack exposes:

```
context_length · eval_batch_size · physical_batch_size · flash_attention
offload_kv_cache_to_gpu · parallel · context_checkpoints
```

The rest are the speculative-decoding group plus `reasoning_budget_message`,
left out deliberately: enabling MTP on a model that does not support it fails the
entire load with a 500, and draft-simple needs a second draft model.

**KV-cache quantization is not reachable at all** — it exists in LM Studio's GUI
settings (`llm.load.llama.kCacheQuantizationType`) but on neither the HTTP API nor
the `lms` CLI. To cut cache memory, lower `context_length`.

`parallel` divides nothing: LM Studio treats `context_length` as **per slot** and
uses a unified KV cache, so extra slots cost ~150 MiB rather than a multiple of
the cache. A ComfyUI graph sends one request at a time, so `1` is correct and
cheapest.

## Reading the answer, not failing on it

A model that fences its JSON in ` ```json `, or writes "Here you go:" first, has
still answered correctly — strict `json.loads` would fail the whole run over
punctuation. `PE Hint Resolve` works through twelve real shapes:

| | |
|---|---|
| bare JSON, multi-line, nested objects | ✅ |
| ` ``` ` and ` ```json ` fences | ✅ |
| prose before, after, or both | ✅ |
| prose containing its own balanced `{braces}` | ✅ |
| trailing comma, including inside a fence | ✅ |
| single-quoted keys | ✅ (only when the answer has no `"` at all) |

Each repair is tried in order of how much it alters the text, and the one that
worked is named in the `report` output.

What it will **not** do is guess. A truncated object, a bare array, or plain prose
raises with the reason instead of inventing a prompt. The repairs never touch
string contents: a prompt containing `,}`, an apostrophe, an escaped quote or a
backslash comes through byte-for-byte.

### Turning a hint into pixels

`wh_ratio` is resolved against a megapixel budget: 1 MP is 1024×1024, each side is
`sqrt(area / (w_ratio * h_ratio))` times its ratio, and every side snaps to the
nearest multiple of `multiple` (default 8) — the same maths as ComfyUI's own
Resolution Selector. `ratio_follow: "<imageN>"` skips that and reports the named
reference's real pixel size, which is why the resolver also takes `images_pipe`.

If neither field yields a size, the node returns `0×0` and explains itself in
`report` instead of raising: a workflow may well take its size from elsewhere, and
the prompt is still good. Only a hint with no prompt text at all raises.

The un-contracted fine-tunes sometimes answer with `rewritten_instruction` instead
of `rewritten_prompt`, or with `rewritten` / `prompt` / `instruction`. All of those
are read — and flagged in `report`, because the miss is a signal that the system
prompt contract was not applied.

## Caching and the seed control

ComfyUI caches a node's outputs and skips it when neither it nor its ancestors
changed. The seed is the one input that silently defeats that: ComfyUI gives every
INT named `seed` (or `noise_seed`) a *control after generate* widget that defaults
to **randomize**, so a fresh seed is sent on each queue, the cache key changes, and
the model is asked again even though nothing else changed.

This node declares that control as `fixed`, so queueing an unchanged graph reuses
the previous answer. Set the control to `randomize` — or just edit the seed value —
when a new answer is what you want. Changing the prompt, the images or any other
input invalidates the cache as usual.

## System prompt presets

The chat node's `system_prompt` dropdown draws from three sources:

| Source | Appears as | Lives in |
|---|---|---|
| `prompts/*.txt` in this pack | `pe_i2i.txt` | this folder — works on a machine that has never run LM Studio |
| Presets saved in LM Studio | `[LM] Qwen-Image-2.1-PE-I2I` | `~/.lmstudio/config-presets/<name>.preset.json` |
| Presets from the LM Studio Hub | `[LM] neil/qwen3-thinking` | `~/.lmstudio/hub/presets/<owner>/<name>/preset.json` |

Only presets that actually carry a system prompt are listed — this dropdown picks
a system prompt, and a preset holding nothing but sampling settings has nothing to
offer it.

The LM Studio entries are **re-read on every run**, not cached at startup, so
editing a prompt in LM Studio's GUI takes effect on the very next queue. Only a
*brand-new* preset needs the node's refresh button (or a restart), because ComfyUI
builds a dropdown's option list once, at startup.

LM Studio has no HTTP endpoint for presets (`/api/v1/presets` returns 404), so the
files are read directly — which is also why this works on a machine where LM
Studio happens to be closed.

## Languages

The UI follows ComfyUI's own language setting. `locales/en/` and `locales/zh/`
ship with the pack; ComfyUI discovers the folder automatically, so another
language is a matter of adding `locales/<code>/nodeDefs.json`.

Node names, descriptions, input labels, tooltips and dropdown option labels are
all translated. **Output socket names are deliberately left alone**: they are the
wiring contract, and keeping them identical means a workflow shared between two
people speaking different languages still lines up.

## Where the PE contracts came from

`pe_i2i.txt` (17 KB) and `pe_t2i.txt` (10 KB) are the PE models' own
`system_prompt.txt` documents. They are what make those models emit the JSON
contract instead of free prose, and pasting one by hand is the most fragile step
in setting them up — which is why they ship here.

If a model answers with `rewritten_instruction` instead of `rewritten_prompt`,
the resolver still extracts the prompt and flags it: that field name is the
un-contracted fine-tune's own habit and almost always means the contract was not
applied.

## Model compatibility

Built and tested against
[`pottokao/Qwen-Image-2.1-PE-{I2I,T2I}-Heretic-GGUF`](https://huggingface.co/pottokao)
— the abliterated community builds — served by LM Studio.

`LLMChat` itself is generic: it talks to any OpenAI-compatible
`/v1/chat/completions` endpoint (Ollama, llama.cpp, OpenRouter, OpenAI, …).
`LMStudioLoadModel` is the one LM Studio-specific node; without it everything
else still works, you just lose control over load parameters.

## Text-to-image needs no images

Unhook `images_pipe` from the encoder and the same graph does T2I: ComfyUI's
encoder declares its autogrow template with `min=0` and takes a text-only path,
returning a `resolution x resolution` latent. The chat node already sends a plain
string when the pipe is empty, and PE Hint Resolve already reports
`wh_ratio`-based sizes for the T2I contract.

The encoder used to refuse an empty pipe. That was a bug: it made the node
unusable for T2I, which is half of what Qwen-Image 2.1 does.
