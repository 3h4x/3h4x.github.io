"""Train a tiny language model from scratch and score it the way the SLM Efficiency Leaderboard does.

    python scripts/2026-12-23-kotlet.py prep                 # download data, train the tokenizer, encode
    python scripts/2026-12-23-kotlet.py train --name kotlet  # 111,696 parameters, 30M tokens
    python scripts/2026-12-23-kotlet.py train --name crumb --d 8 --layers 1 --heads 1 --kv 1 --ff 16
    python scripts/2026-12-23-kotlet.py train --name p339k --d 96 --heads 6 --ff 192            # the size sweep
    python scripts/2026-12-23-kotlet.py train --name p886k --d 128 --layers 4 --heads 8 --ff 384
    python scripts/2026-12-23-kotlet.py train --name p2m --d 192 --layers 6 --heads 6 --ff 448
    python scripts/2026-12-23-kotlet.py score runs/kotlet    # dev set: the benchmarks' *train* splits
    python scripts/2026-12-23-kotlet.py baselines            # the same tests scored by counting, no network
    python scripts/2026-12-23-kotlet.py score runs/kotlet --split test   # the standard evaluation sets
    python scripts/2026-12-23-kotlet.py baselines --split test

Scores are zero-shot multiple choice, as in lm-evaluation-harness 0.4: each answer is scored by the summed
log-probability of its tokens after the question, and acc_norm divides that by the answer's length in characters.
An answer longer than the model's context keeps only its last tokens (the harness stops with an error there instead).
The dev set uses the training splits of the four benchmarks, so the standard evaluation sets stay unseen while choosing settings.
"""
import argparse, json, math, os, re, time
import numpy as np

DATA = "data"
COSMO = ["stories", "openstax", "stanford", "web_samples_v2"]   # four subsets of HuggingFaceTB/cosmopedia


def prep(a):
    import pyarrow.parquet as pq
    from huggingface_hub import hf_hub_download, list_repo_files
    from tokenizers import Tokenizer, models, trainers, pre_tokenizers, decoders
    os.makedirs(DATA, exist_ok=True)
    # The tokenizer is trained on the first 30,000 documents of one FineWeb-Edu file: 1,024 tokens, digits split.
    fwe = hf_hub_download("HuggingFaceFW/fineweb-edu", "sample/10BT/000_00000.parquet", repo_type="dataset", local_dir=DATA)
    docs = []
    for b in pq.ParquetFile(fwe).iter_batches(batch_size=20000, columns=["text"]):
        docs += b.column(0).to_pylist()
        if len(docs) >= 30000: break
    tk = Tokenizer(models.BPE())
    tk.pre_tokenizer = pre_tokenizers.Sequence([pre_tokenizers.Digits(individual_digits=True),
                                                pre_tokenizers.ByteLevel(add_prefix_space=False)])
    tk.decoder = decoders.ByteLevel()
    tk.train_from_iterator(docs[:30000], trainers.BpeTrainer(vocab_size=1024, special_tokens=["<|endoftext|>"],
                           initial_alphabet=pre_tokenizers.ByteLevel.alphabet(), show_progress=False))
    tk.save(f"{DATA}/tokenizer.json")
    eos = tk.token_to_id("<|endoftext|>")
    # Training data: the first file of each Cosmopedia subset, every document followed by <|endoftext|>.
    files = list_repo_files("HuggingFaceTB/cosmopedia", repo_type="dataset")
    for sub in COSMO:
        f = sorted(x for x in files if x.startswith(f"data/{sub}/"))[0]
        path = hf_hub_download("HuggingFaceTB/cosmopedia", f, repo_type="dataset", local_dir=f"{DATA}/cosmo")
        out, n, buf = [], 0, []
        def flush():
            nonlocal n
            for e in tk.encode_batch(buf):
                out.append(np.array(e.ids + [eos], dtype=np.uint16)); n += len(e.ids) + 1
        for b in pq.ParquetFile(path).iter_batches(batch_size=5000, columns=["text"]):
            for t in b.column(0).to_pylist():
                buf.append(t)
                if len(buf) == 2000:
                    flush(); buf = []
            if n >= 60_000_000: break
        if buf and n < 60_000_000: flush()
        arr = np.concatenate(out)[:60_000_000]; arr.tofile(f"{DATA}/{sub}.bin"); print(sub, len(arr), "tokens")
    for split in ("dev", "test"):
        json.dump(load_eval(split), open(f"{DATA}/eval_{split}.json", "w"))


def load_eval(split):
    """dev = the benchmarks' training splits (10,000 items at most per task); test = the leaderboard's sets."""
    import datasets
    def hs(t):
        t = t.strip().replace(" [title]", ". "); t = re.sub("\\[.*?\\]", "", t); return t.replace("  ", " ")
    dev = split == "dev"
    cap = lambda d: d.select(range(min(len(d), 10000))) if dev else d
    h = cap(datasets.load_dataset("Rowan/hellaswag", split="train" if dev else "validation"))
    p = cap(datasets.load_dataset("baber/piqa", split="train" if dev else "validation"))
    out = {"hellaswag": [(hs(d["activity_label"] + ": " + d["ctx_a"] + " " + d["ctx_b"].capitalize()),
                          [hs(e) for e in d["endings"]], int(d["label"])) for d in h],
           "piqa": [("Question: " + d["goal"] + "\nAnswer:", [d["sol1"], d["sol2"]], int(d["label"])) for d in p]}
    for k, name in (("arc_easy", "ARC-Easy"), ("arc_challenge", "ARC-Challenge")):
        d = datasets.load_dataset("allenai/ai2_arc", name, split="train" if dev else "test")
        out[k] = [("Question: " + x["question"] + "\nAnswer:", x["choices"]["text"],
                   x["choices"]["label"].index(x["answerKey"])) for x in d]
    return out


def train(a):
    import torch
    from transformers import LlamaConfig, LlamaForCausalLM, PreTrainedTokenizerFast
    torch.manual_seed(a.seed); np.random.seed(a.seed)
    out = f"runs/{a.name}"; os.makedirs(out, exist_ok=True)
    cfg = LlamaConfig(vocab_size=1024, hidden_size=a.d, intermediate_size=a.ff, num_hidden_layers=a.layers,
                      num_attention_heads=a.heads, num_key_value_heads=a.kv, head_dim=a.d // a.heads,
                      max_position_embeddings=a.ctx, rms_norm_eps=1e-6, rope_theta=10000.0, tie_word_embeddings=True,
                      bos_token_id=0, eos_token_id=0, pad_token_id=0, attention_bias=False, mlp_bias=False)
    model = LlamaForCausalLM(cfg).to(a.device)
    P = sum(t.numel() for t in model.parameters())
    srcs = [np.memmap(f"{DATA}/{s}.bin", dtype=np.uint16, mode="r") for s in COSMO]
    assert a.bs % len(COSMO) == 0, "--bs must be a multiple of the number of data subsets"
    L, rows = a.ctx, a.bs // len(COSMO)          # each step: the same number of rows from every subset
    steps = a.tokens // (a.bs * L)
    decay = [t for t in model.parameters() if t.dim() >= 2]
    other = [t for t in model.parameters() if t.dim() < 2]
    opt = torch.optim.AdamW([{"params": decay, "weight_decay": 0.1}, {"params": other, "weight_decay": 0}],
                            lr=a.lr, betas=(0.9, 0.95), eps=1e-8)
    def lr_at(s):                                # 100 warm-up steps, then cosine down to a tenth
        if s < 100: return a.lr * (s + 1) / 100
        q = (s - 100) / max(1, steps - 100); return a.lr * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * q)))
    t0 = time.time(); model.train()
    for s in range(steps):                       # one pass, in order: no token is seen twice
        xs, ys = [], []
        for src in srcs:
            base = s * rows * L
            x = torch.from_numpy(src[base:base + rows * L + 1].astype(np.int64))
            idx = torch.arange(rows)[:, None] * L + torch.arange(L)[None]
            xs.append(x[idx]); ys.append(x[idx + 1])
        xb, yb = torch.cat(xs), torch.cat(ys)
        for g in opt.param_groups: g["lr"] = lr_at(s)
        logits = model(input_ids=xb.to(a.device)).logits
        loss = torch.nn.functional.cross_entropy(logits.float().view(-1, 1024), yb.to(a.device).view(-1))
        opt.zero_grad(set_to_none=True); loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0); opt.step()
        if s % 500 == 0 or s == steps - 1: print(f"step {s}/{steps} loss {loss.item():.3f}")
    model.to("cpu").save_pretrained(out)
    tok = PreTrainedTokenizerFast(tokenizer_file=f"{DATA}/tokenizer.json", eos_token="<|endoftext|>",
                                  pad_token="<|endoftext|>", bos_token="<|endoftext|>")
    tok.model_max_length = L; tok.save_pretrained(out)
    meta = dict(vars(a), params=P, tokens_seen=steps * a.bs * L, seconds=round(time.time() - t0, 1))
    json.dump(meta, open(f"{out}/meta.json", "w"), indent=1); print(meta)


def requests(tok, items):
    """(question index, context tokens, answer tokens) for every answer option, split as lm-eval does."""
    reqs = []
    for qi, (ctx, choices, _) in enumerate(items):
        c = tok(ctx, add_special_tokens=False).input_ids
        for ch in choices:
            whole = tok(ctx + " " + ch, add_special_tokens=False).input_ids
            reqs.append((qi, whole[:len(c)], whole[len(c):]))
    return reqs


def summarize(data, lls):
    """acc and acc_norm per task from one log-likelihood per answer option, then S."""
    res = {}
    for task, items in data.items():
        ll, acc, norm, k = lls[task], 0, 0, 0
        for ctx, choices, gold in items:
            v = np.array(ll[k:k + len(choices)]); k += len(choices)
            acc += v.argmax() == gold
            norm += (v / np.array([len(c) for c in choices])).argmax() == gold
        res[task] = {"acc": 100 * acc / len(items), "acc_norm": 100 * norm / len(items)}
    n = {t: r["acc_norm"] for t, r in res.items()}
    res["S"] = ((n["hellaswag"] - 25) / .75 + ((n["arc_easy"] - 25) / .75 + (n["arc_challenge"] - 25) / .75) / 2
                + (n["piqa"] - 50) / .5) / 3
    return res


def device(name):
    import torch
    if name != "auto": return name
    return "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"


def score(a):
    import torch
    from transformers import AutoModelForCausalLM, PreTrainedTokenizerFast
    dev = device(a.device)
    model = AutoModelForCausalLM.from_pretrained(a.path).to(dev).eval()
    tok = PreTrainedTokenizerFast.from_pretrained(a.path)
    maxlen = model.config.max_position_embeddings
    data = json.load(open(f"{DATA}/eval_{a.split}.json"))
    lls = {}
    for task, items in data.items():
        reqs = requests(tok, items)
        ll = [0.0] * len(reqs)
        order = sorted(range(len(reqs)), key=lambda i: -(len(reqs[i][1]) + len(reqs[i][2])))
        with torch.no_grad():
            for b in range(0, len(order), 64):
                ids = order[b:b + 64]
                seqs = [((reqs[i][1] + reqs[i][2])[-(maxlen + 1):], len(reqs[i][2])) for i in ids]
                T = max(len(s) for s, _ in seqs) - 1
                x = torch.zeros(len(seqs), T, dtype=torch.long)
                for j, (s, _) in enumerate(seqs): x[j, :len(s) - 1] = torch.tensor(s[:-1])
                lp = model(input_ids=x.to(dev)).logits.float().log_softmax(-1).cpu()
                for j, (s, n) in enumerate(seqs):
                    r = lp[j, :len(s) - 1].gather(-1, torch.tensor(s[1:])[:, None])[:, 0]
                    ll[ids[j]] = r[-n:].sum().item()
        lls[task] = ll
    res = summarize(data, lls)
    meta = json.load(open(f"{a.path}/meta.json"))
    res["E15"] = res["S"] / (meta["params"] * meta["tokens_seen"]) * 1e15
    json.dump(res, open(f"{a.path}/{a.split}.json", "w"), indent=1); print(json.dumps(res, indent=1))


def baselines(a):
    """Score the tests by counting the 30M training tokens Kotlet reads (7.5M from each subset): no network."""
    from transformers import PreTrainedTokenizerFast
    tok = PreTrainedTokenizerFast(tokenizer_file=f"{DATA}/tokenizer.json")
    uni, big = np.zeros(1024), np.zeros((1024, 1024))
    for sub in COSMO:
        t = np.memmap(f"{DATA}/{sub}.bin", dtype=np.uint16, mode="r")[:7_500_000].astype(np.int64)
        uni += np.bincount(t, minlength=1024); np.add.at(big, (t[:-1], t[1:]), 1)
    data = json.load(open(f"{DATA}/eval_{a.split}.json"))
    lp_uni = np.log((uni + 1) / (uni + 1).sum())
    out = {}
    for name, alpha in (("unigram", None), ("bigram, add 0.1", 0.1), ("bigram, add 1", 1.0)):
        if alpha: lp_big = np.log((big + alpha) / (big + alpha).sum(1, keepdims=True))
        lls = {}
        for task, items in data.items():
            ll = []
            for _, c, ans in requests(tok, items):
                if alpha is None: ll.append(lp_uni[ans].sum())            # how common each answer token is
                else:                                                      # which token follows which,
                    w = np.array(c[-1:] + ans)                             # starting from the question's last token
                    ll.append(lp_big[w[:-1], w[1:]].sum())
            lls[task] = ll
        out[name] = summarize(data, lls)["S"]; print(f"{name}: S = {out[name]:.2f}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(); sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prep")
    t = sub.add_parser("train")
    t.add_argument("--name", required=True); t.add_argument("--seed", type=int, default=1)
    t.add_argument("--d", type=int, default=48); t.add_argument("--layers", type=int, default=3)
    t.add_argument("--heads", type=int, default=4); t.add_argument("--kv", type=int, default=2)
    t.add_argument("--ff", type=int, default=96); t.add_argument("--ctx", type=int, default=256)
    t.add_argument("--tokens", type=int, default=30_000_000); t.add_argument("--bs", type=int, default=32)
    t.add_argument("--lr", type=float, default=3e-3); t.add_argument("--device", default="auto")
    s = sub.add_parser("score")
    s.add_argument("path"); s.add_argument("--split", default="dev"); s.add_argument("--device", default="auto")
    b = sub.add_parser("baselines"); b.add_argument("--split", default="dev")
    a = p.parse_args()
    if a.cmd == "train": a.device = device(a.device)
    {"prep": prep, "train": train, "score": score, "baselines": baselines}[a.cmd](a)
