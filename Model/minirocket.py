"""
MiniROCKET Multivariate Transform for 2-RX Wi-Fi CSI Time Series Classification.

Faithful implementation of:
  A. Dempster, D. F. Schmidt, and G. I. Webb,
  "MiniROCKET: A Very Fast (Almost) Deterministic Transform for Time Series Classification,"
  Proc. 27th ACM SIGKDD Conference on Knowledge Discovery & Data Mining (KDD), 2021, pp. 248-257,
  together with the authors' Multivariate channel-combination extension.

Key properties:
  1. Fixed bank of 84 length-9 kernels (`C(9, 3) = 84`, weights in `{-1, +2}`, zero-sum).
  2. Deterministic log-spaced dilations covering time scales from 9 samples up to window length `T`.
  3. Alternating zero-padding (`(dilation_idx + kernel_idx) % 2`).
  4. Multivariate CSI support: flattens `(N, C, T, S)` into `(N, C*S, T)` and assigns each
     `(dilation, kernel)` a random subset of `1..9` channels to sum before convolving.
  5. Low-discrepancy golden-ratio quantile biases calibrated strictly on training windows.
  6. Proportion of Positive Values (PPV) pooling only, vectorized via PyTorch grouped `F.conv1d`.
"""

from __future__ import annotations

from itertools import combinations
import numpy as np
import torch
import torch.nn.functional as F

# Golden ratio fractional step for low-discrepancy quantile sampling in (0, 1)
_PHI = (np.sqrt(5.0) - 1.0) * 0.5


def _build_84_kernels() -> np.ndarray:
    """Build the fixed 84 MiniROCKET length-9 kernels (6 entries = -1, 3 entries = +2)."""
    kernels = np.full((84, 9), -1.0, dtype=np.float32)
    for idx, (a, b, c) in enumerate(combinations(range(9), 3)):
        kernels[idx, a] = 2.0
        kernels[idx, b] = 2.0
        kernels[idx, c] = 2.0
    return kernels[:, None, :]  # (84, 1, 9) for grouped conv1d


_KERNELS_84_NP = _build_84_kernels()


def _to_multivariate_nmt(X: np.ndarray) -> np.ndarray:
    """
    Convert CSI windows `(N, C, T, S)` or multivariate series `(N, M, T)` into contiguous
    float32 `(N, M, T)` where each `(channel, subcarrier)` is one time series of length `T`.
    """
    arr = np.asarray(X, dtype=np.float32)
    if arr.ndim == 4:
        N, C, T, S = arr.shape
        return np.ascontiguousarray(arr.transpose(0, 1, 3, 2).reshape(N, C * S, T))
    if arr.ndim == 3:
        return np.ascontiguousarray(arr)
    raise ValueError(f"Expected 4D (N, C, T, S) or 3D (N, M, T) array, got shape {arr.shape}.")


def _fit_dilations(
    input_length: int,
    num_features: int,
    max_dilations_per_kernel: int = 32,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Compute deterministic log-spaced dilations and per-dilation bias counts per kernel,
    matching Dempster et al. (KDD 2021).
    """
    num_features_per_kernel = max(1, num_features // 84)
    true_max = min(num_features_per_kernel, max(1, max_dilations_per_kernel))
    multiplier = num_features_per_kernel / float(true_max)

    max_exponent = np.log2(max(1.0, (input_length - 1) / 8.0))
    raw_dilations = np.logspace(0.0, max_exponent, true_max, base=2.0).astype(np.int32)
    raw_dilations = np.maximum(raw_dilations, 1)

    dilations, counts = np.unique(raw_dilations, return_counts=True)
    num_features_per_dilation = np.maximum(1, (counts * multiplier).astype(np.int32))

    # Adjust so sum(num_features_per_dilation) == num_features_per_kernel exactly
    diff = num_features_per_kernel - int(num_features_per_dilation.sum())
    idx = 0
    while diff > 0:
        num_features_per_dilation[idx % len(dilations)] += 1
        diff -= 1
        idx += 1
    while diff < 0:
        pos = idx % len(dilations)
        if num_features_per_dilation[pos] > 1:
            num_features_per_dilation[pos] -= 1
            diff += 1
        idx += 1
        if idx > 10 * len(dilations):
            break

    return dilations.astype(np.int32), num_features_per_dilation.astype(np.int32)


class MiniRocketMultivariate:
    """
    Multivariate MiniROCKET feature transformer for CSI windows `(N, C, T, S)` -> `(N, D)`.
    """

    def __init__(
        self,
        num_features: int = 9996,
        max_dilations_per_kernel: int = 32,
        seed: int = 42,
        batch_size: int = 256,
    ) -> None:
        self.num_features = max(84, (num_features // 84) * 84)
        self.max_dilations_per_kernel = max_dilations_per_kernel
        self.seed = seed
        self.batch_size = batch_size

        self.num_channels_: int | None = None
        self.input_length_: int | None = None
        self.dilations_: np.ndarray | None = None                 # (D_dil,)
        self.num_features_per_dilation_: np.ndarray | None = None # (D_dil,)
        self.channel_masks_: np.ndarray | None = None             # (D_dil, 84, M) uint8
        self.biases_: list[np.ndarray] | None = None              # list of (84, n_f_d) float32

    @property
    def output_dim(self) -> int:
        if self.num_features_per_dilation_ is None:
            return self.num_features
        return int(self.num_features_per_dilation_.sum()) * 84

    def fit(self, X: np.ndarray) -> MiniRocketMultivariate:
        """
        Calibrate dilations, multivariate channel combinations, and quantile biases
        strictly on training data `X` (shape `(N, C, T, S)` or `(N, M, T)`).
        """
        X_nmt = _to_multivariate_nmt(X)
        N, M, T = X_nmt.shape
        if T < 9:
            raise ValueError(f"MiniROCKET requires window time length T >= 9, got T={T}.")

        rng = np.random.default_rng(self.seed)
        dilations, nf_per_dil = _fit_dilations(
            input_length=T,
            num_features=self.num_features,
            max_dilations_per_kernel=self.max_dilations_per_kernel,
        )
        n_dil = len(dilations)

        # Multivariate channel combinations: k ~ floor(2^Uniform(0, log2(min(M, 9) + 1)))
        max_ch = min(M, 9)
        log2_max = np.log2(max_ch + 1.0)
        channel_masks = np.zeros((n_dil, 84, M), dtype=np.uint8)
        for d_idx in range(n_dil):
            for k_idx in range(84):
                k_ch = int(np.clip(np.floor(2.0 ** rng.uniform(0.0, log2_max)), 1, M))
                chosen = rng.choice(M, size=k_ch, replace=False)
                channel_masks[d_idx, k_idx, chosen] = 1

        # Calibrate biases from low-discrepancy quantiles of random training convolutions
        kernels_t = torch.from_numpy(_KERNELS_84_NP)  # (84, 1, 9)
        biases_list: list[np.ndarray] = []
        q_counter = 1

        with torch.no_grad():
            for d_idx in range(n_dil):
                d = int(dilations[d_idx])
                n_f = int(nf_per_dil[d_idx])
                pad_even = (d_idx % 2 == 0)

                # Pick one random training sample per kernel (84 samples)
                sample_ids = rng.integers(0, N, size=84)
                x_sel = torch.from_numpy(X_nmt[sample_ids])  # (84, M, T)
                mask_f = torch.from_numpy(channel_masks[d_idx].astype(np.float32))  # (84, M)
                # Sum selected channels per kernel -> (1, 84, T)
                x_comb = (x_sel * mask_f[:, :, None]).sum(dim=1).unsqueeze(0)

                p_idx = np.arange(0, 84, 2) if pad_even else np.arange(1, 84, 2)
                u_idx = np.arange(1, 84, 2) if pad_even else np.arange(0, 84, 2)

                z_p = F.conv1d(
                    x_comb[:, p_idx, :], kernels_t[p_idx], dilation=d, padding=4 * d, groups=42
                )[0].numpy()  # (42, T)
                z_u = F.conv1d(
                    x_comb[:, u_idx, :], kernels_t[u_idx], dilation=d, padding=0, groups=42
                )[0].numpy()  # (42, T - 8*d)

                b_dil = np.empty((84, n_f), dtype=np.float32)
                for local_i, k_idx in enumerate(p_idx):
                    qs = (np.arange(q_counter, q_counter + n_f, dtype=np.float64) * _PHI) % 1.0
                    q_counter += n_f
                    b_dil[k_idx] = np.quantile(z_p[local_i], qs).astype(np.float32)
                for local_i, k_idx in enumerate(u_idx):
                    qs = (np.arange(q_counter, q_counter + n_f, dtype=np.float64) * _PHI) % 1.0
                    q_counter += n_f
                    b_dil[k_idx] = np.quantile(z_u[local_i], qs).astype(np.float32)

                biases_list.append(b_dil)

        self.num_channels_ = M
        self.input_length_ = T
        self.dilations_ = dilations
        self.num_features_per_dilation_ = nf_per_dil
        self.channel_masks_ = channel_masks
        self.biases_ = biases_list
        return self

    @torch.no_grad()
    def transform(self, X: np.ndarray) -> np.ndarray:
        """Transform CSI windows `(N, C, T, S)` or `(N, M, T)` into `(N, D)` PPV features."""
        assert (
            self.dilations_ is not None
            and self.num_features_per_dilation_ is not None
            and self.channel_masks_ is not None
            and self.biases_ is not None
            and self.num_channels_ is not None
        ), "MiniRocketMultivariate must be fit before calling transform()."

        X_nmt = _to_multivariate_nmt(X)
        N, M, T = X_nmt.shape
        if M != self.num_channels_:
            raise ValueError(
                f"Channel/subcarrier count mismatch: MiniROCKET was fit with M={self.num_channels_} "
                f"(C*S), but got M={M}."
            )
        max_d = int(self.dilations_.max())
        if T < 1 + 8 * max_d:
            raise ValueError(
                f"Input window length T={T} is shorter than required by max dilation {max_d} "
                f"(need T >= {1 + 8 * max_d})."
            )

        kernels_t = torch.from_numpy(_KERNELS_84_NP)
        n_dil = len(self.dilations_)
        out_features = np.empty((N, self.output_dim), dtype=np.float32)

        # Pre-convert per-dilation masks and biases once
        masks_t = [torch.from_numpy(self.channel_masks_[i].astype(np.float32)) for i in range(n_dil)]
        biases_t = [torch.from_numpy(self.biases_[i]) for i in range(n_dil)]

        for start in range(0, N, self.batch_size):
            end = min(N, start + self.batch_size)
            xb = torch.from_numpy(X_nmt[start:end])  # (B, M, T)
            B = end - start
            col_offset = 0

            for d_idx in range(n_dil):
                d = int(self.dilations_[d_idx])
                pad_even = (d_idx % 2 == 0)
                p_idx = np.arange(0, 84, 2) if pad_even else np.arange(1, 84, 2)
                u_idx = np.arange(1, 84, 2) if pad_even else np.arange(0, 84, 2)

                # Combine selected multivariate channels for all 84 kernels: (B, 84, T)
                x_comb = torch.einsum("km,bmt->bkt", masks_t[d_idx], xb)

                z_p = F.conv1d(
                    x_comb[:, p_idx, :], kernels_t[p_idx], dilation=d, padding=4 * d, groups=42
                )  # (B, 42, T)
                z_u = F.conv1d(
                    x_comb[:, u_idx, :], kernels_t[u_idx], dilation=d, padding=0, groups=42
                )  # (B, 42, T - 8*d)

                b_p = biases_t[d_idx][p_idx]  # (42, n_f)
                b_u = biases_t[d_idx][u_idx]  # (42, n_f)

                ppv_p = (z_p.unsqueeze(-1) > b_p[None, :, None, :]).float().mean(dim=2).reshape(B, -1)
                ppv_u = (z_u.unsqueeze(-1) > b_u[None, :, None, :]).float().mean(dim=2).reshape(B, -1)

                w_p = ppv_p.shape[1]
                w_u = ppv_u.shape[1]
                out_features[start:end, col_offset : col_offset + w_p] = ppv_p.numpy()
                col_offset += w_p
                out_features[start:end, col_offset : col_offset + w_u] = ppv_u.numpy()
                col_offset += w_u

        return out_features

    def fit_transform(self, X: np.ndarray) -> np.ndarray:
        return self.fit(X).transform(X)

    def state_dict(self) -> dict:
        assert (
            self.dilations_ is not None
            and self.num_features_per_dilation_ is not None
            and self.channel_masks_ is not None
            and self.biases_ is not None
            and self.num_channels_ is not None
            and self.input_length_ is not None
        )
        return {
            "num_features": self.num_features,
            "max_dilations_per_kernel": self.max_dilations_per_kernel,
            "seed": self.seed,
            "batch_size": self.batch_size,
            "num_channels": self.num_channels_,
            "input_length": self.input_length_,
            "dilations": torch.from_numpy(self.dilations_),
            "num_features_per_dilation": torch.from_numpy(self.num_features_per_dilation_),
            "channel_masks": torch.from_numpy(self.channel_masks_),
            "biases": [torch.from_numpy(b) for b in self.biases_],
        }

    @classmethod
    def from_state_dict(cls, state: dict) -> MiniRocketMultivariate:
        obj = cls(
            num_features=int(state["num_features"]),
            max_dilations_per_kernel=int(state["max_dilations_per_kernel"]),
            seed=int(state["seed"]),
            batch_size=int(state.get("batch_size", 256)),
        )
        obj.num_channels_ = int(state["num_channels"])
        obj.input_length_ = int(state["input_length"])
        obj.dilations_ = np.asarray(state["dilations"], dtype=np.int32)
        obj.num_features_per_dilation_ = np.asarray(state["num_features_per_dilation"], dtype=np.int32)
        obj.channel_masks_ = np.asarray(state["channel_masks"], dtype=np.uint8)
        obj.biases_ = [np.asarray(b, dtype=np.float32) for b in state["biases"]]
        return obj
