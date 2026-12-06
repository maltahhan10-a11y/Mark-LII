"""The tokenizer, fitted to what this model will actually read.

An off-the-shelf 32k vocabulary is built for the open web. This model reads
two narrow things: short spoken commands, and the JSON tool calls they map
onto. Fitting the vocabulary to that is worth real latency -- `computer_
settings`, `action`, `volume_down` and `{"tool":` become single tokens
instead of five or six, which shortens every prompt and every generated
call, and generation cost is per token.

The vocabulary is deliberately small. At d=768 every 1,000 vocabulary
entries costs 0.77M parameters in the (tied) embedding, so 16k rather than
32k frees ~12M parameters to spend on depth instead -- and depth is where
capability lives at this size. It also halves the width of the output
softmax, which is computed for every generated token.

Arabic and Turkish are in the training text on purpose: the user speaks
them, and a vocabulary that has never seen Arabic script will explode every
Arabic command into bytes.
"""
from __future__ import annotations

import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
TOK_PATH = BASE_DIR / "brain" / "corpus" / "tokenizer.json"

# The grammar of a tool call is fixed, so it should never be spelled out.
SPECIALS = ["<pad>", "<unk>", "<s>", "</s>", "<user>", "<call>", "<reply>", "<end>"]


def corpus_lines() -> list[str]:
    """Everything the tokenizer should be fitted on."""
    from brain.data import load
    from brain.schema import declarations

    lines: list[str] = []
    for row in load():
        lines.append(row["say"])
        lines.append(json.dumps({"tool": row["tool"], "args": row["args"]},
                                ensure_ascii=False))
    # The schema itself: tool and parameter names must be cheap tokens even
    # for tools that happen to have few examples yet.
    for tool in declarations():
        lines.append(tool["name"])
        lines.append((tool.get("description") or "")[:400])
        for name, spec in ((tool.get("parameters") or {}).get("properties") or {}).items():
            lines.append(f"{name} {spec.get('description', '')}"[:200])
    return [l for l in lines if l and l.strip()]


def train(vocab_size: int = 16_000, path: Path | None = None) -> dict:
    from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers

    path = path or TOK_PATH
    lines = corpus_lines()
    if len(lines) < 200:
        raise RuntimeError(f"only {len(lines)} lines of text — generate data first")

    tok = Tokenizer(models.BPE(unk_token="<unk>"))
    # ByteLevel so nothing is ever unrepresentable: an emoji, a stray control
    # character or an unseen script degrades to bytes rather than <unk>.
    tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=True)
    tok.decoder = decoders.ByteLevel()
    tok.train_from_iterator(lines, trainers.BpeTrainer(
        vocab_size=vocab_size, special_tokens=SPECIALS, min_frequency=2,
        initial_alphabet=pre_tokenizers.ByteLevel.alphabet()))
    path.parent.mkdir(parents=True, exist_ok=True)
    tok.save(str(path))

    sample = "turn the volume down a bit"
    return {"vocab": tok.get_vocab_size(), "lines": len(lines),
            "sample_tokens": len(tok.encode(sample).ids), "path": str(path)}


def load():
    from tokenizers import Tokenizer
    if not TOK_PATH.exists():
        raise FileNotFoundError("no tokenizer yet — run: python -m brain.tokenizer")
    return Tokenizer.from_file(str(TOK_PATH))


def token_ids() -> dict[str, int]:
    t = load()
    return {s: t.token_to_id(s) for s in SPECIALS}


if __name__ == "__main__":
    print(train())
