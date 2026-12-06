"""The model itself: a small decoder-only transformer, built for latency.

At 150M parameters the interesting question is not "how clever can this be"
-- it will never out-think Gemini -- but "how fast can it decide". What it
replaces is a network round trip: roughly half a second of Wi-Fi, TLS and a
datacentre queue before JARVIS can so much as change the volume. A local
model that answers a routine command in ten milliseconds is not a worse
Gemini, it is a different and better answer to that particular question.

So every architectural choice here is bought with inference latency in mind:

* **Grouped-query attention.** Generation speed at this size is bound by
  memory bandwidth, not arithmetic, and the KV cache is most of the traffic.
  Four KV heads feeding twelve query heads cuts that cache by three quarters
  for a quality cost that is barely measurable at this scale.
* **Tied embeddings.** A 32k vocabulary at d=768 is 24.6M parameters; an
  untied output head spends that twice. Tying them buys the budget back and
  spends it on depth, which is where the capability is.
* **RMSNorm, RoPE, SwiGLU.** All three are strictly cheaper or strictly
  better per parameter than the LayerNorm/learned-position/GELU originals,
  and RoPE means the context length is not baked into the weights.
* **A short context.** Attention is quadratic. Commands are short; 1024
  tokens is ample and keeps the cache small.

Nothing here is novel -- it is the Llama shape, scaled down -- and that is
deliberate. Every piece is something the ecosystem has already tuned.
"""
from __future__ import annotations

from dataclasses import dataclass

import mlx.core as mx
import mlx.nn as nn


@dataclass
class Config:
    vocab_size: int = 32_000
    dim: int = 768
    n_layers: int = 22
    n_heads: int = 12
    n_kv_heads: int = 4          # grouped-query: 12 query heads share 4 KV
    ffn_dim: int = 2048          # SwiGLU has three matrices, so ~2.7x not 4x
    ctx: int = 1024
    norm_eps: float = 1e-5
    rope_base: float = 10_000.0

    @property
    def head_dim(self) -> int:
        return self.dim // self.n_heads

    def params(self) -> int:
        """Parameter count, computed rather than guessed."""
        embed = self.vocab_size * self.dim                 # tied: counted once
        per_layer = (
            self.dim * self.n_heads * self.head_dim        # q
            + 2 * self.dim * self.n_kv_heads * self.head_dim  # k, v
            + self.n_heads * self.head_dim * self.dim      # o
            + 3 * self.dim * self.ffn_dim                  # SwiGLU gate/up/down
            + 2 * self.dim                                 # two RMSNorm gains
        )
        return embed + self.n_layers * per_layer + self.dim


class Attention(nn.Module):
    def __init__(self, c: Config):
        super().__init__()
        self.n_heads, self.n_kv = c.n_heads, c.n_kv_heads
        self.hd = c.head_dim
        self.scale = self.hd ** -0.5
        self.q = nn.Linear(c.dim, c.n_heads * self.hd, bias=False)
        self.k = nn.Linear(c.dim, c.n_kv_heads * self.hd, bias=False)
        self.v = nn.Linear(c.dim, c.n_kv_heads * self.hd, bias=False)
        self.o = nn.Linear(c.n_heads * self.hd, c.dim, bias=False)
        self.rope = nn.RoPE(self.hd, traditional=False, base=c.rope_base)

    def __call__(self, x, mask=None, cache=None):
        B, T, _ = x.shape
        q = self.q(x).reshape(B, T, self.n_heads, self.hd).transpose(0, 2, 1, 3)
        k = self.k(x).reshape(B, T, self.n_kv, self.hd).transpose(0, 2, 1, 3)
        v = self.v(x).reshape(B, T, self.n_kv, self.hd).transpose(0, 2, 1, 3)

        if cache is not None:                    # generation: extend, don't recompute
            ck, cv = cache
            offset = ck.shape[2]
            q, k = self.rope(q, offset=offset), self.rope(k, offset=offset)
            k, v = mx.concatenate([ck, k], axis=2), mx.concatenate([cv, v], axis=2)
        else:
            q, k = self.rope(q), self.rope(k)

        # scaled_dot_product_attention expands the KV groups itself, so the
        # cache stays at n_kv heads -- which is the whole point of GQA.
        out = mx.fast.scaled_dot_product_attention(q, k, v, scale=self.scale, mask=mask)
        out = out.transpose(0, 2, 1, 3).reshape(B, T, -1)
        return self.o(out), (k, v)


class FeedForward(nn.Module):
    def __init__(self, c: Config):
        super().__init__()
        self.gate = nn.Linear(c.dim, c.ffn_dim, bias=False)
        self.up = nn.Linear(c.dim, c.ffn_dim, bias=False)
        self.down = nn.Linear(c.ffn_dim, c.dim, bias=False)

    def __call__(self, x):
        return self.down(nn.silu(self.gate(x)) * self.up(x))


class Block(nn.Module):
    def __init__(self, c: Config):
        super().__init__()
        self.n1 = nn.RMSNorm(c.dim, eps=c.norm_eps)
        self.attn = Attention(c)
        self.n2 = nn.RMSNorm(c.dim, eps=c.norm_eps)
        self.ffn = FeedForward(c)

    def __call__(self, x, mask=None, cache=None):
        h, cache = self.attn(self.n1(x), mask, cache)
        x = x + h
        return x + self.ffn(self.n2(x)), cache


class Brain(nn.Module):
    """The whole model. `__call__` for training, `generate` for use."""

    def __init__(self, c: Config):
        super().__init__()
        self.c = c
        self.embed = nn.Embedding(c.vocab_size, c.dim)
        self.blocks = [Block(c) for _ in range(c.n_layers)]
        self.norm = nn.RMSNorm(c.dim, eps=c.norm_eps)

    def __call__(self, idx, cache=None):
        x = self.embed(idx)
        mask = None
        if idx.shape[1] > 1:
            mask = nn.MultiHeadAttention.create_additive_causal_mask(idx.shape[1])
            mask = mask.astype(x.dtype)
        new_cache = []
        for i, block in enumerate(self.blocks):
            x, kv = block(x, mask, None if cache is None else cache[i])
            new_cache.append(kv)
        x = self.norm(x)
        # Tied: the embedding matrix is the output projection, transposed.
        return self.embed.as_linear(x), new_cache

    def generate(self, prompt: mx.array, max_tokens: int = 64, temp: float = 0.0,
                 stop: list[int] | None = None):
        """Yield tokens one at a time, reusing the KV cache.

        Greedy by default: a tool call is not a creative act, and sampling
        only adds ways to emit malformed JSON.
        """
        stop = set(stop or [])
        logits, cache = self(prompt[None])
        for _ in range(max_tokens):
            last = logits[:, -1, :]
            tok = (mx.argmax(last, axis=-1) if temp == 0
                   else mx.random.categorical(last * (1 / temp)))
            t = int(tok.item())
            if t in stop:
                return
            yield t
            logits, cache = self(tok[None] if tok.ndim else tok.reshape(1, 1), cache)


def build(**overrides) -> tuple[Brain, Config]:
    c = Config(**overrides)
    return Brain(c), c
