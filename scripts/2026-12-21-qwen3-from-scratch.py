"""Qwen3-0.6B, forward pass from scratch in numpy.

Part 1 of the "inside a small model" series. No torch, no transformers:
read the weights file by hand, run the 28 layers, pick the next token.

    pip install numpy==2.5.5 tokenizers==0.23.3 huggingface_hub==2.8.0
    python 2026-12-21-qwen3-from-scratch.py "Luke, I am your"

Pass --lens to print what the model would answer after each layer and where
the last token's attention goes; add --watch=" father" to follow one token.
Pass --check to compare the logits with the reference implementation
(needs torch==2.16.0 and transformers==5.27.1 as well).

Tested with Python 3.14. tokenizers 1.0 changed its interface; use the 0.23 line pinned above.
"""

import json
import struct
import sys

import numpy as np

MODEL = "Qwen/Qwen3-0.6B"


# --- 1. The weights file: a JSON header, then raw numbers -------------------

def load_safetensors(path):
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]  # header length, 8 bytes
        header = json.loads(f.read(n))         # name -> dtype, shape, byte range
        weights = {}
        for name, meta in header.items():
            # lm_head.weight is a byte-for-byte copy of the embedding table (tied embeddings)
            if name in ("__metadata__", "lm_head.weight"):
                continue
            start, end = meta["data_offsets"]
            assert meta["dtype"] == "BF16"
            f.seek(8 + n + start)              # offsets count from the end of the header
            raw = np.fromfile(f, dtype=np.uint16, count=(end - start) // 2)
            # bfloat16 is the top 16 bits of a float32: shift them back into place
            weights[name] = (raw.astype(np.uint32) << 16).view(np.float32).reshape(meta["shape"])
    return weights


# --- 2. The building blocks -------------------------------------------------

def rms_norm(x, w, eps=1e-6):
    # scale each vector to unit root-mean-square, then by a learned per-dimension gain
    return x / np.sqrt(np.mean(x * x, axis=-1, keepdims=True) + eps) * w


def rope(x, positions, theta=1_000_000.0):
    # rotate pairs of dimensions by an angle that grows with the position
    d = x.shape[-1]
    freqs = 1.0 / theta ** (np.arange(0, d, 2) / d)        # 64 frequencies
    angles = positions[:, None] * freqs[None, :]           # (seq, 64)
    cos = np.cos(np.concatenate([angles, angles], -1))     # (seq, 128)
    sin = np.sin(np.concatenate([angles, angles], -1))
    x1, x2 = x[..., : d // 2], x[..., d // 2 :]
    rotated = np.concatenate([-x2, x1], -1)
    return x * cos + rotated * sin


def softmax(x):
    x = x - x.max(-1, keepdims=True)
    e = np.exp(x)
    return e / e.sum(-1, keepdims=True)


def silu(x):
    return x / (1.0 + np.exp(-x))


def attention(x, W, i, cfg, positions):
    p = f"model.layers.{i}.self_attn."
    seq = x.shape[0]
    nh, nkv, hd = cfg["num_attention_heads"], cfg["num_key_value_heads"], cfg["head_dim"]

    q = (x @ W[p + "q_proj.weight"].T).reshape(seq, nh, hd)    # 16 query heads
    k = (x @ W[p + "k_proj.weight"].T).reshape(seq, nkv, hd)   # 8 key heads
    v = (x @ W[p + "v_proj.weight"].T).reshape(seq, nkv, hd)   # 8 value heads

    q = rms_norm(q, W[p + "q_norm.weight"])                     # Qwen3: normalise q and k per head
    k = rms_norm(k, W[p + "k_norm.weight"])
    q = rope(q.transpose(1, 0, 2), positions)                   # (heads, seq, hd)
    k = rope(k.transpose(1, 0, 2), positions)
    v = v.transpose(1, 0, 2)

    k = np.repeat(k, nh // nkv, axis=0)                         # each key head serves 2 query heads
    v = np.repeat(v, nh // nkv, axis=0)

    scores = q @ k.transpose(0, 2, 1) / np.sqrt(hd)             # (heads, seq, seq)
    future = np.triu(np.ones((seq, seq), dtype=bool), k=1)
    scores[:, future] = -np.inf                                 # a token may not look ahead
    weights = softmax(scores)
    out = weights @ v                                           # (heads, seq, hd)
    out = out.transpose(1, 0, 2).reshape(seq, nh * hd)
    return out @ W[p + "o_proj.weight"].T, weights


def mlp(x, W, i):
    p = f"model.layers.{i}.mlp."
    gate = x @ W[p + "gate_proj.weight"].T     # 1024 -> 3072
    up = x @ W[p + "up_proj.weight"].T         # 1024 -> 3072
    return (silu(gate) * up) @ W[p + "down_proj.weight"].T  # 3072 -> 1024


# --- 3. The whole model ----------------------------------------------------

def forward(ids, W, cfg, trace=None):
    positions = np.arange(len(ids), dtype=np.float64)
    x = W["model.embed_tokens.weight"][ids]                     # (seq, 1024)
    for i in range(cfg["num_hidden_layers"]):
        a, attn = attention(rms_norm(x, W[f"model.layers.{i}.input_layernorm.weight"]), W, i, cfg, positions)
        x = x + a                                               # residual: add, never replace
        x = x + mlp(rms_norm(x, W[f"model.layers.{i}.post_attention_layernorm.weight"]), W, i)
        if trace is not None:
            trace.append({"layer": i, "x": x.copy(), "attn": attn})
    x = rms_norm(x, W["model.norm.weight"])
    return x @ W["model.embed_tokens.weight"].T                 # tied: the embedding table, read backwards


def main():
    from huggingface_hub import snapshot_download
    from tokenizers import Tokenizer

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    prompt = args[0] if args else "Luke, I am your"
    path = snapshot_download(MODEL, allow_patterns=["*.json", "*.safetensors"])
    cfg = json.load(open(f"{path}/config.json"))
    tok = Tokenizer.from_file(f"{path}/tokenizer.json")
    W = load_safetensors(f"{path}/model.safetensors")

    print(f"parameters: {sum(w.size for k, w in W.items() if k != 'lm_head.weight'):,}")
    ids = tok.encode(prompt).ids
    print("tokens:", [tok.decode([t]) for t in ids], ids)

    logits = forward(np.array(ids), W, cfg)
    probs = softmax(logits[-1])
    for t in np.argsort(-probs)[:5]:
        print(f"  {probs[t]:6.1%}  {tok.decode([int(t)])!r}")

    # greedy generation: append the most likely token, run again
    out = list(ids)
    for _ in range(12):
        out.append(int(np.argmax(forward(np.array(out), W, cfg)[-1])))
    print("greedy:", repr(tok.decode(out)))

    if "--lens" in sys.argv:
        # logit lens: read the last token's stream after every layer with the final norm and table
        watch = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--watch=")]
        watch_id = tok.encode(watch[0]).ids[0] if watch else None
        trace = []
        forward(np.array(ids), W, cfg, trace)
        E = W["model.embed_tokens.weight"]
        states = [E[ids[-1]]] + [t["x"][-1] for t in trace]
        print("\nlayer  norm   top 3" + (f"   (rank of {watch[0]!r})" if watch else ""))
        for layer, s in enumerate(states):
            p = softmax(rms_norm(s, W["model.norm.weight"]) @ E.T)
            top = ", ".join(f"{tok.decode([int(t)])!r} {p[t]:.0%}" for t in np.argsort(-p)[:3])
            rank = f"   #{int((p > p[watch_id]).sum()) + 1} {p[watch_id]:.1%}" if watch else ""
            print(f"{layer:5d} {np.linalg.norm(s):6.1f}   {top}{rank}")
        print("\nattention of the last token, averaged over heads:")
        print("layer  " + "  ".join(f"{tok.decode([t])!r:>8}" for t in ids))
        for t in trace:
            print(f"{t['layer'] + 1:5d}  " + "  ".join(f"{w:8.0%}" for w in t["attn"][:, -1].mean(0)))

    if "--check" in sys.argv:
        import torch
        from transformers import AutoModelForCausalLM

        ref = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.float32)
        with torch.no_grad():
            ref_logits = ref(torch.tensor([ids])).logits[0].numpy()
        diff = np.abs(ref_logits - logits).max()
        print(f"max |difference| vs transformers: {diff:.2e} (logits range {logits.min():.1f}..{logits.max():.1f})")
        print("same top-1 at every position:", bool((ref_logits.argmax(-1) == logits.argmax(-1)).all()))


if __name__ == "__main__":
    main()
