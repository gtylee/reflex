"""Optional CPU experiment with the two public, pinned, pretrained models."""
import argparse
import json
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import torch

from data import series
from experiment import environment

V1_CODE = "10269ae7e48d13eff40f42529096fe7283f0dcf0"
V2_CODE = "758d6255624b562dc27cbc9250d86dd33f3ae946"
V1_WEIGHTS = "43ebaaff068c1390785c387b3e5178df3f4c92ca"
V2_WEIGHTS = "352636173653592b6dceb3fbeee9224ca97952a9"
PREFIX = 192


def difference(a, b):
    return float((a - b).abs().max())


def v1_tokens(model, tokens, carry=None):
    """Use the existing block implementation and intercept each cell's public-to-PyTorch hooks."""
    next_states = {}
    with ExitStack() as hooks:
        for idx, block in enumerate(model.blocks):
            def restore(cell, args, kwargs, i=idx):
                return args, {**kwargs, "state": None if carry is None else carry[i]}

            def capture(cell, args, result, i=idx):
                next_states[i] = result[1]

            cell = block.slstm_layer.slstm_cell
            hooks.callback(cell.register_forward_pre_hook(restore, with_kwargs=True).remove)
            hooks.callback(cell.register_forward_hook(capture).remove)
        quantiles = model._forward_model_tokenized(tokens)
    return quantiles, next_states


def probe_v1(raw, local):
    from tirex import load_model
    from tirex.models.tirex import TiRexZero

    if local is None:
        model = load_model("NX-AI/TiRex", device="cpu", hf_kwargs={"revision": V1_WEIGHTS})
    else:
        model = TiRexZero.from_pretrained(str(local), backend="torch", device="cpu")
    model.eval()
    patch_size = model.config.input_patch_size
    cut = PREFIX // patch_size
    public, _ = model.forecast(raw, prediction_length=patch_size, dynamic_padding=True)
    tokens, scale = model.tokenizer.input_transform(raw)
    old_tokens, _ = model.tokenizer.input_transform(raw[:, :PREFIX])

    def continued(first):
        _, carry = v1_tokens(model, first)
        q, _ = v1_tokens(model, tokens[:, cut:], carry)
        final = model.tokenizer.output_transform(q[:, :, -1:], scale).transpose(1, 2)
        return final, carry

    fixed, state = continued(tokens[:, :cut])
    naive, _ = continued(old_tokens)
    torch.testing.assert_close(fixed, public, rtol=1e-3, atol=1e-3)
    assert difference(naive, public) > .01
    return dict(code_commit=V1_CODE, checkpoint_revision=V1_WEIGHTS, layers=len(state),
                first_state_shape=list(state[0].shape), patch_size=patch_size,
                state_bytes=sum(s.numel() * s.element_size() for s in state.values()),
                forecast_shape=list(public.shape), fixed_token_max_abs_error=difference(fixed, public),
                stale_prefix_max_abs_error=difference(naive, public),
                old_token_max_abs_change=difference(old_tokens, tokens[:, :cut]))


def v2_chunk(model, tokens, masks, states=None):
    """Drive the existing stack, explicitly opting into forward-state returns on every layer."""
    x = tokens
    after = []
    for i, block in enumerate(model.stack):
        cell = block.time_mixer.fwd_cell
        if states is not None:
            initial = states[i]
        elif block.time_mixer.cell_type == "slstm":
            initial = {"time_mixer": cell.zero_state(x.shape[0], x)}
        else:
            b, h = x.shape[0], cell.config.num_heads
            k, v = cell.qk_dim // h, cell.v_dim // h
            initial = {"time_mixer": (x.new_zeros(b, h, k, v), x.new_zeros(b, h, k), x.new_zeros(b, h))}
        x, state = block(x, *masks[:3], state=initial, indices=masks[3])
        after.append(state)
    return model.output_patch_embedding(model.stack_out_norm(x)), after


def probe_v2(raw, local):
    from tirex2 import TimeseriesType, load_model

    adapter = load_model(local or "NX-AI/TiRex-2", device="cpu", hf_kwargs={"revision": V2_WEIGHTS})
    model = adapter.model
    cut = PREFIX // model.input_patch_size

    def forecast(x):
        item = TimeseriesType(target=x, past_covariates=None, future_covariates=None)
        return adapter.forecast([item], prediction_length=32, tta_diff=False,
                                tta_sign_flip=False, pad_context=False)[0]

    public = forecast(raw)
    # Both contexts plus the 320 future slots land on the loader's four-patch boundary.
    # Never commit forecast placeholders to the observed state.
    old = {}

    def save_prefix(x, *masks):
        old["tokens"] = x[:, :cut].clone()
        old["head"], old["state"] = v2_chunk(model, old["tokens"], masks)
        rest, _ = v2_chunk(model, x[:, cut:], masks, old["state"])
        return torch.cat((old["head"], rest), dim=1)

    with patch.object(model, "_stack", save_prefix):
        forecast(raw[:, :PREFIX])

    diagnostics = {}

    def split_same_tokens(x, *masks):
        diagnostics["old_embedding_max_abs_change"] = difference(old["tokens"], x[:, :cut])
        first, states = v2_chunk(model, x[:, :cut], masks)
        rest, _ = v2_chunk(model, x[:, cut:], masks, states)
        return torch.cat((first, rest), dim=1)

    def reuse_old_prefix(x, *masks):
        rest, _ = v2_chunk(model, x[:, cut:], masks, old["state"])
        return torch.cat((old["head"], rest), dim=1)

    with patch.object(model, "_stack", split_same_tokens):
        fixed = forecast(raw)
    with patch.object(model, "_stack", reuse_old_prefix):
        naive = forecast(raw)
    torch.testing.assert_close(fixed, public, rtol=1e-3, atol=1e-3)
    assert difference(naive, public) > .01
    state_tensors = []
    for layer in old["state"]:
        carry = layer["time_mixer"]
        state_tensors.extend(carry if isinstance(carry, tuple) else [carry])
    return dict(code_commit=V2_CODE, checkpoint_revision=V2_WEIGHTS, layers=len(old["state"]),
                layer_types=[b.time_mixer.cell_type for b in model.stack],
                state_bytes=sum(t.numel() * t.element_size() for t in state_tensors),
                patch_size=model.input_patch_size, forecast_shape=list(public.shape),
                fixed_token_max_abs_error=difference(fixed, public),
                stale_prefix_max_abs_error=difference(naive, public), **diagnostics)


@torch.inference_mode()
def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--v1-local", type=Path, help="Optional pinned model.ckpt")
    p.add_argument("--v2-local", type=Path, help="Optional directory with the pinned config.json and model.safetensors")
    p.add_argument("--out", type=Path, default=Path("results/tirex_probe.json"))
    args = p.parse_args()
    torch.set_num_threads(1)
    raw = torch.from_numpy(series(2032, 1, 320)[0])
    raw[:, PREFIX:] += 2.0  # make the change in normalization observable
    # Some upstream modules decorate forward with torch.compile even when the loader
    # has compile=False. Compare both paths in eager mode on the same kernels.
    with torch.compiler.set_stance("force_eager"):
        v1 = probe_v1(raw, args.v1_local)
        v2 = probe_v2(raw, args.v2_local)
    result = dict(environment=environment(torch.device("cpu")), seed=2032, prefix=PREFIX, total=raw.numel(),
                  suffix_offset=2., compiler_stance="force_eager", v1=v1, v2=v2)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
