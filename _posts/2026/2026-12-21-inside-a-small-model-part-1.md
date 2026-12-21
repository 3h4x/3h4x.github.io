---
layout: post
title: "Inside a small model, part 1: one sentence through Qwen3-0.6B, in numpy"
date: 2026-12-21 17:00:00 +0100
categories: tech
tags: [ai, llm, transformers, qwen, numpy, interpretability, machine-learning, inside-a-small-model]
comments: True
---

I use language models every day and have benchmarked plenty of them on this blog. I can tell you which one is cheaper per task and which one narrates its arithmetic. This time I wanted to go back to the beginning and work out, step by step and with Claude Opus 5.5 as my investigation buddy, exactly what happens between typing "Luke, I am your" and the model answering... " friend". Not the diagram from a lecture, but every multiplication, in code I can read and check. So this is the start of a series where we take one small model apart, piece by piece, and write down what we find. It's meant for learning, mine and yours: every number here comes from code you can run on a laptop, with no GPU.

The model is **Qwen3-0.6B**: 596 million parameters, small enough to poke at on a CPU, and built from the same parts as today's large open models. In this first part, we read its weights file by hand, rebuild the whole forward pass in about 100 lines of numpy, check it against the reference implementation, and then look at what the model "thinks" after each of its 28 layers, and why Darth Vader turns into a friend.

<!-- readmore -->

*What you need: you can read Python and know a little numpy (arrays, their shapes, and `a @ b` for matrix multiplication). No machine learning background is assumed. Terms with a dotted underline have a short explanation: hover over them, or tap them on a phone.*

## The plan for the series

- **Part 1 (this one):** the whole path from text to the next token, written from scratch, plus a first look inside.
- **Next parts:** attention up close (what each head looks at, and why most of it goes to the first token), the MLP layers and where facts seem to live, and switching parts off to see what breaks.

The code for this part is a single file, [`scripts/2026-12-21-qwen3-from-scratch.py`](https://github.com/3h4x/3h4x.github.io/blob/master/scripts/2026-12-21-qwen3-from-scratch.py). The model itself uses nothing but numpy; `tokenizers` turns text into numbers and `huggingface_hub` downloads the files.

```sh
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install numpy==2.5.5 tokenizers==0.23.3 huggingface_hub==2.8.0
python scripts/2026-12-21-qwen3-from-scratch.py "Luke, I am your"
python scripts/2026-12-21-qwen3-from-scratch.py "Luke, I am your" --lens --watch=" father"
```

You need Python 3.12 or newer and about 5 GB of free memory; the first run downloads the model, 1.5 GB. The versions are pinned because these libraries change their interfaces between major releases. On my laptop the first command takes about 20 seconds and prints the tokens, the top five answers and a greedy continuation. The second takes under a minute and also prints what the model would answer after each layer and where its attention goes, the two tables behind the last sections of this post.

## What's in the box

Download the model from {% include gl.html k="hugging-face" %} and you get a handful of files. Three matter:

- **`config.json`**: the shape of the network. 28 {% include gl.html k="layer" text="layers" %}, {% include gl.html k="vector" text="vectors" %} of 1,024 numbers, 16 attention heads, a vocabulary of 151,936 {% include gl.html k="token" text="tokens" %}.
- **`tokenizer.json`**: how text becomes token numbers and back.
- **`model.safetensors`**: 1.5 GB of {% include gl.html k="weights" %}.

The weights file is simpler than it sounds. The first 8 bytes say how long a JSON header is. The header lists every tensor: its name, its shape and where its bytes start and end. After that come the raw numbers, one tensor after another. That's the whole format:

```python
with open(path, "rb") as f:
    n = struct.unpack("<Q", f.read(8))[0]  # header length
    header = json.loads(f.read(n))         # name -> dtype, shape, byte range
```

The numbers are stored as **{% include gl.html k="bfloat16" %}**: 16 bits each, which are simply the top half of a normal 32-bit float. numpy has no bfloat16 type, but it doesn't need one. Shift the 16 bits left by 16 and you have a float32:

```python
f.seek(8 + n + start)                     # jump to this tensor's bytes
raw = np.fromfile(f, dtype=np.uint16, count=(end - start) // 2)
weights[name] = (raw.astype(np.uint32) << 16).view(np.float32).reshape(meta["shape"])
```

There are 311 tensors. One layer's worth looks like this (the shapes are `[out, in]`):

```
model.layers.0.input_layernorm.weight            [1024]
model.layers.0.self_attn.q_proj.weight           [2048, 1024]
model.layers.0.self_attn.k_proj.weight           [1024, 1024]
model.layers.0.self_attn.v_proj.weight           [1024, 1024]
model.layers.0.self_attn.q_norm.weight           [128]
model.layers.0.self_attn.k_norm.weight           [128]
model.layers.0.self_attn.o_proj.weight           [1024, 2048]
model.layers.0.post_attention_layernorm.weight   [1024]
model.layers.0.mlp.gate_proj.weight              [3072, 1024]
model.layers.0.mlp.up_proj.weight                [3072, 1024]
model.layers.0.mlp.down_proj.weight              [1024, 3072]
```

That block repeats 28 times. Add the embedding table at the start and one more norm at the end, and you have the entire model. Counting them gives 596,049,920 {% include gl.html k="parameter" text="parameters" %}, and here is where they sit:

{% include diagrams/qwen-params.html %}

A quarter of the model is the dictionary: one row of 1,024 numbers for each of the 151,936 tokens. The MLP layers hold the largest share, 44%. One detail explains the file size: 596 million parameters at 2 bytes each is 1.19 GB, but the file is 1.5 GB. The output layer reuses the embedding table (more on that below), yet the file stores a second copy of it under the name `lm_head.weight`. I checked: the two are identical, byte for byte, so the script skips the copy.

## The path of one sentence

Here is the whole trip, step by step. The figure follows our five tokens through it; the sections after it go through the same steps in code.

{% include diagrams/qwen-path.html %}

### Step 1: text becomes tokens

The model never sees letters. The {% include gl.html k="tokenizer" %} cuts text into pieces from a fixed list and replaces each piece with its number in that list:

```
"Luke, I am your"  ->  ['Luke', ',', ' I', ' am', ' your']
                   ->  [58347, 11, 358, 1079, 697]
```

Common English words are one token each, and the space belongs to the word after it. That matters more than it looks: `" father"` (with a space) is token 6981, and `"father"` without one is token 23017, a completely different row in the table. Less common text is split into smaller pieces:

```
"unbelievably"              -> ['un', 'belie', 'vably']
"Luke, jestem twoim ojcem"  -> ['Luke', ',', ' jest', 'em', ' two', 'im', ' o', 'j', 'cem']
"1234567"                   -> ['1', '2', '3', '4', '5', '6', '7']
```

The Polish line means the same as the English one, yet "jestem twoim ojcem" takes seven tokens where "I am your father" takes four, and "ojcem" (father) is chopped into three meaningless pieces. The answer is worse too: after "Luke, jestem twoim" the top guesses are word fragments at 2 to 4% each. A {% include gl.html k="model-size" %} model has seen far less Polish than English, and it shows. Numbers are split one digit per token, a deliberate choice in Qwen's tokenizer: every number is built from the same ten digit tokens, instead of a vocabulary full of arbitrary chunks like "123" and "4567".

### Step 2: tokens become vectors

Each token number picks one row from the {% include gl.html k="embedding" text="embedding table" %}: 1,024 numbers that stand for that token. Our five tokens give a {% include gl.html k="matrix" %} of 5 x 1,024. That matrix is the **{% include gl.html k="residual-stream" %}**, and everything that follows reads from it and adds to it.

```python
x = W["model.embed_tokens.weight"][ids]   # (5, 1024)
```

### Step 3: twenty-eight layers

Every layer does the same two things, in the same order, each with its own weights:

```python
for i in range(28):
    x = x + attention(rms_norm(x, ...), ...)   # tokens look at each other
    x = x + mlp(rms_norm(x, ...), ...)         # each token is processed on its own
```

Note the `x = x + ...`. A layer never replaces the residual stream; it **adds** to it. Whatever a layer writes stays there for every later layer to read. That's why it's called a stream, and it is the single most useful idea for reading the rest of this series.

**{% include gl.html k="rmsnorm" %}** comes first in each half. It rescales each token's vector so its numbers have a root-mean-square of 1, then multiplies each dimension by a learned weight. Without it, the numbers would grow from layer to layer until nothing works. One line:

```python
def rms_norm(x, w, eps=1e-6):
    return x / np.sqrt(np.mean(x * x, axis=-1, keepdims=True) + eps) * w
```

**{% include gl.html k="attention" text="Attention" %}** is the only place where tokens exchange information. Each token computes three vectors from its own state:

- a **query**: what am I looking for?
- a **key**: what do I contain?
- a **value**: what do I pass on if someone looks at me?

Each token compares its query with the keys of itself and all earlier tokens, turns the scores into weights that sum to 1 ({% include gl.html k="softmax" %}) and takes the weighted average of their values. Qwen3 does this 16 times in parallel, as 16 **{% include gl.html k="head" text="heads" %}** of 128 numbers each, so different heads can look for different things. Four more details matter here; the last three are typical of recent models:

- **The causal mask.** A token may look at itself and earlier tokens, never later ones. That's what makes the model predict the *next* token instead of copying it.
- **Grouped-query attention.** There are 16 query heads but only 8 key and value heads; each key/value head serves two query heads. It halves the memory needed for keys and values when generating long texts, at little cost in quality.
- **RoPE.** Attention by itself has almost no idea of order: apart from the mask, "dog bites man" and "man bites dog" would look the same. Rotary position embeddings fix that by rotating each query and key by an angle that depends on the token's position, so the score between two tokens depends on how far apart they are.
- **QK-norm.** Qwen3 runs RMSNorm over each head's query and key before comparing them, which keeps the scores in a sane range.

```python
scores = q @ k.transpose(0, 2, 1) / np.sqrt(128)    # (heads, seq, seq)
scores[:, future] = -np.inf                          # no looking ahead
out = softmax(scores) @ v
```

**Attention on numbers.** The real vectors have 128 numbers, which is too many to follow by eye, so here is the same arithmetic with made-up vectors of two numbers and three tokens. Say the query of " your" asks "who is speaking?", and each token's key says what it is:

```
query of " your"   [2, 0]          looking for: the speaker
key of " I"        [1, 0]          I am the speaker
key of " am"       [0, 1]          I am a verb
key of " your"     [0.5, 0.5]      a bit of both

scores (q . k)     [2, 0, 1]       one dot product per key
/ sqrt(2)          [1.41, 0, 0.71] 2 numbers per vector, so divide by sqrt(2)
softmax            [0.58, 0.14, 0.28]   weights that sum to 1

values             " I" [10, 0]   " am" [0, 10]   " your" [5, 5]
output             0.58 x [10, 0] + 0.14 x [0, 10] + 0.28 x [5, 5] = [7.2, 2.8]
```

" your" takes most of its new information from " I", because that key matched the query best. " am" still gets 14%: softmax never gives exactly zero, so every earlier token passes on a little. Dividing by the square root of the vector size keeps the scores from growing with longer vectors; the real heads divide by the square root of 128, about 11.3.

**RoPE on numbers.** Now the positions. Take the same two-number query and key, both `[1, 0]`, and turn each one by 0.5 radians (about 29 degrees) per position. A query at position 3 turns by 1.5 radians and a key at position 1 by 0.5. Their dot product is 0.54. Move both two positions further, to 10 and 8: both arrows now point somewhere else, but the angle between them is still 1 radian, and the score is 0.54 again. Put them 6 apart, at 10 and 4, and the score falls to -0.99. Same two vectors, different distance, different score:

{% include diagrams/qwen-rope.html %}

Qwen3 does this to every head's query and key. It splits the 128 numbers into 64 pairs and turns each pair at its own speed, from 1 radian per position for the fastest pair to about a millionth of a radian for the slowest. The fast pairs tell neighbouring words apart; the slow ones still tell apart positions tens of thousands of tokens away.

**The {% include gl.html k="mlp" %}** works on each token alone. It widens the vector from 1,024 to 3,072 numbers twice, multiplies the two together with a gate (this variant is called {% include gl.html k="swiglu" %}), and narrows the result back to 1,024:

```python
def mlp(x, W, i):
    gate = x @ W[...gate_proj].T                     # 1024 -> 3072
    up   = x @ W[...up_proj].T                       # 1024 -> 3072
    return (silu(gate) * up) @ W[...down_proj].T     # 3072 -> 1024
```

60% of each layer's parameters are here. Attention decides *which* information moves between tokens; the MLP is where most of the computation on it happens.

### Step 4: vectors become a probability for every token

After the last layer, only the last token's vector matters for the next word. It gets one final RMSNorm and is multiplied by the embedding table, read backwards: a {% include gl.html k="dot-product" %} with each of the 151,936 token rows. Those 151,936 scores ({% include gl.html k="logits" %}) go through softmax and become probabilities:

```
   6.2%  ' friend'
   3.1%  ' best'
   2.5%  ' teacher'
   2.1%  ' father'
   2.0%  ' first'
```

Reusing the input table for the output is called **tied embeddings**, and small models do it to save parameters: an untied output layer would add another 155 million. To generate text, pick a token, append it, and run everything again. Always picking the top token ("greedy" decoding) gives:

> Luke, I am your friend, and I am not a member of the organization.

No Darth Vader in sight. Note how flat the distribution is: the winner has 6.2%, and the famous answer is fourth with 2.1%. The model isn't sure at all, and greedy decoding hides that by always taking the top token. We'll come back to why it picks " friend" below.

## Checking the work

Writing a model from scratch is only useful if it's the same model. The script has a `--check` flag that runs the official `transformers` implementation on the same tokens and compares. It needs two more packages (`pip install torch==2.16.0 transformers==5.27.1`, a bigger download):

```
max |difference| vs transformers: 2.48e-04 (logits range -12.5..15.2)
same top-1 at every position: True
```

The largest gap anywhere is a few ten-thousandths, on scores that range over almost 28, and every position picks the same top token. What's left is ordinary {% include gl.html k="float32-rounding" %} from doing the operations in a different order. A {% include gl.html k="forward-pass" %} over the five tokens takes about two seconds on a laptop CPU, which is slow for a product and fine for learning.

## A first look inside: the logit lens

Since every layer adds to the same stream, we can stop after any layer and ask: if the model had to answer now, what would it say? Take the last token's vector at that point, apply the final norm and the output table, and read the top tokens. This trick is called the **logit lens**. `--lens` prints this for every layer; here is our sentence:

{% include diagrams/qwen-lens.html %}

Several things stand out:

- **Layer 0 predicts the word it's standing on.** Before any layer runs, the stream holds only the embedding of " your". With tied embeddings, the closest output token to that vector is " your" itself, at practically 100%.
- **For most of the model, the answer is " own".** It leads at layer 5 with 84%, keeps coming back through the middle layers and holds 85 to 91% in layers 20 to 22. In between, the top guesses are noise: line breaks, word fragments, even Chinese and Vietnamese tokens. "Your own" is simply the most common way to continue "I am your", so the early and middle layers bet on grammar and frequency, not on Star Wars.
- **Layers 23 and 24 change the subject.** " friend" jumps from 6th place to 2nd at layer 23 and to 1st at layer 24, with " partner" second at 21%. It peaks at 54% after layer 25.
- **" father" is there all along, just never in front.** It climbs from about 24,000th place after the first layer to 73rd at layer 12, 12th at layer 20, and 4th or 5th from layer 23 on. Its best is 6.8%, at layer 24.
- **The last layers take confidence back.** For one layer " best" leads ("your best friend", perhaps), and after layer 28 " friend" is down to 6.2%, with the rest spread over " best", " teacher", " father" and " first". The final layers of many models do this; why, and whether it helps, is a question for a later part.

The size of the stream tells a similar story. The last token's vector has a {% include gl.html k="norm" %} of 0.9 at the embedding, about 50 by the middle layers, 300 at layer 23 and 665 at the end. Every layer keeps adding to it, and the late layers add the most. One caveat: the logit lens reads middle layers with the output table built for the last one, so early readings are rough. They show what direction the stream points in, not a calibrated probability.

## So does it know who Luke's father is?

It does. Give it one more clue and the fact comes out:

| Prompt | Top answer |
|---|---|
| `Luke, I am your` | " friend" 6.2% (" father" 4th, 2.1%) |
| `Darth Vader: Luke, I am your` | **" father" 23.7%** |
| `In Star Wars, Darth Vader is Luke Skywalker's` | **" father" 20.6%** |
| `No, I am your` (the line as the film actually has it) | " friend" 23.1%, " assistant" 10.7% |

So the fact is in the weights, and adding a speaker's name is enough to get it out. Greedy decoding then writes "Luke, I am your father. I have always been your father." The last layers cut confidence here too: " father" reaches 88% at layer 24 and ends at 23.7%. What the bare line lacks is a reason to think of a film. "I am your ___", said to someone by name, reads to this model like a conversation, and the model on Hugging Face is not a raw text predictor: Qwen {% include gl.html k="post-training" text="trained it further" %} to be a chat assistant. Look at the runners-up for "No, I am your": " friend", " assistant". It answers as what it was trained to be.

Two more quotes show the same two failures. `I'm sorry Dave, I'm afraid I can't` gets " help" (30%), not HAL's "do that": the assistant's polite refusal wins over 2001: A Space Odyssey. And `Arnold Schwarzenegger in Terminator 2: "Hasta la vista,` shows a memory that is too weak: " baby" rises to 6th place at layer 21, then fades and ends 66th. The model has seen the line, but not often enough for it to survive to the output. Small models know a lot of things a little.

## One more thing: where attention goes

The `--lens` run also prints where each layer's attention went. Averaged over the 16 heads, here is how much of the last token's attention lands on each earlier token:

{% include diagrams/qwen-attn.html %}

From layer 4 on, most of the attention (54 to 92%) goes to "Luke". It is tempting to read that as the model thinking hard about Luke. It isn't. "Luke" is simply the first token, and with "The capital of France is" a similar share, 55 to 89%, goes to "The". This is a known pattern, usually called an **attention sink**: softmax forces every head's weights to sum to 1, so a head that has nothing useful to look at needs somewhere harmless to put them, and the first token, which every later token can see, becomes that place. The rest goes mostly to the words right before the gap, " am" and " your" itself, up to a fifth each. Why the first token, and what individual heads do with the rest, is what part 2 is about.

## Try it yourself

The script takes any prompt. A few worth trying:

- `"Darth Vader: Luke, I am your" --lens --watch=" father"`, and find the layer where " father" takes over. If you get layer 22, your setup matches mine.
- `"The capital of France is"` gives " Paris" at 66%, and " Paris" takes first place at layer 23. A plain fact with no chat-like framing is much easier for it.
- `"2 + 2 ="` gives a space at 92%. There is no " 4" token: digits stand alone, so the model writes a space first and "4" next.
- Your own language. Count the tokens and compare the answer with English.

What I take from this part: there is no hidden machinery. A model this size is a table of token vectors, 28 copies of the same two-step block and the same table read backwards, and all of it fits in about 100 lines you can step through with a debugger. What's interesting is not the code but what the weights learned to do with it, and that's what the rest of the series is for.

Know what you are doing and have fun!

3h4x

Sources:
- [Qwen3-0.6B model card and weights, Hugging Face](https://huggingface.co/Qwen/Qwen3-0.6B)
- [Qwen3 Technical Report, Qwen team](https://arxiv.org/abs/2505.09388)
- [Attention Is All You Need, Vaswani et al.](https://arxiv.org/abs/1706.03762)
- [RoFormer: Enhanced Transformer with Rotary Position Embedding, Su et al.](https://arxiv.org/abs/2104.09864)
- [GLU Variants Improve Transformer, Shazeer](https://arxiv.org/abs/2002.05202)
- [GQA: Training Generalized Multi-Query Transformer Models, Ainslie et al.](https://arxiv.org/abs/2305.13245)
- [interpreting GPT: the logit lens, nostalgebraist](https://www.lesswrong.com/posts/AcKRB8wDpdaN6v6ru/interpreting-gpt-the-logit-lens)
- [Efficient Streaming Language Models with Attention Sinks, Xiao et al.](https://arxiv.org/abs/2309.17453)
- [safetensors format, Hugging Face](https://github.com/huggingface/safetensors)
