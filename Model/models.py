"""
Neural network architectures for 1TX-2RX Wi-Fi CSI Sensing:
  1. `CSIEncoder`: Lightweight 2D CNN feature extractor over (Channels, Time, Subcarriers)
  2. `SupervisedCSICNN`: End-to-end supervised CNN classifier (Workflow 1)
  3. `SimCLRCSIModel`, `CSIAugmentor`, `nt_xent_loss`, `vicreg_loss`, `barlow_twins_loss`:
     Self-supervised pretraining on raw unlabeled CSI data (Workflow 2)
"""

from __future__ import annotations

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F


class ConvBlock(nn.Module):
    """2D Convolution + BatchNorm + GELU + MaxPool over (Time, Subcarriers)."""

    def __init__(
        self,
        in_ch: int,
        out_ch: int,
        stride: tuple[int, int] = (1, 1),
        pool: tuple[int, int] | None = (2, 2),
    ) -> None:
        super().__init__()
        layers: list[nn.Module] = [
            nn.Conv2d(in_ch, out_ch, kernel_size=3, stride=stride, padding=1, bias=False),
            nn.BatchNorm2d(out_ch),
            nn.GELU(),
        ]
        if pool is not None:
            layers.append(nn.MaxPool2d(kernel_size=pool))
        self.net = nn.Sequential(*layers)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class CSIEncoder(nn.Module):
    """
    Small 2D CNN Encoder shared by both Supervised and Self-Supervised workflows.

    Input shape:  `(B, C, T, S)` — e.g. `(B, 4, 64, 52)` (20 MHz) or `(B, 4, 64, 166)` (40 MHz HT)
    Output shape: `(B, embed_dim)` — default `embed_dim = 128`
    """

    def __init__(self, in_channels: int = 4, embed_dim: int = 128) -> None:
        super().__init__()
        self.in_channels = in_channels
        self.embed_dim = embed_dim

        self.features = nn.Sequential(
            ConvBlock(in_channels, 24, stride=(1, 2), pool=(2, 2)),  # -> (B, 24, T/2, S/4)
            ConvBlock(24, 48, stride=(1, 1), pool=(2, 2)),           # -> (B, 48, T/4, S/8)
            ConvBlock(48, 96, stride=(1, 1), pool=None),             # -> (B, 96, T/4, S/8)
            nn.AdaptiveAvgPool2d((1, 1)),                            # -> (B, 96, 1, 1)
        )
        self.proj = nn.Sequential(
            nn.Flatten(),
            nn.Linear(96, embed_dim),
            nn.LayerNorm(embed_dim),
            nn.GELU(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.proj(self.features(x))


class SupervisedCSICNN(nn.Module):
    """End-to-end Supervised Small CNN Classifier (Workflow 1)."""

    def __init__(
        self,
        in_channels: int = 4,
        num_classes: int = 4,
        embed_dim: int = 128,
        dropout: float = 0.25,
    ) -> None:
        super().__init__()
        self.encoder = CSIEncoder(in_channels=in_channels, embed_dim=embed_dim)
        self.classifier = nn.Sequential(
            nn.Dropout(p=dropout),
            nn.Linear(embed_dim, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        emb = self.encoder(x)
        return self.classifier(emb)


class SimCLRCSIModel(nn.Module):
    """
    Self-Supervised CSI Model supporting SimCLR, VICReg, and Barlow Twins.
    - Default args (`proj_dim=64, use_bn=False, l2_normalize=True`) preserve backward compatibility.
    - Paper Eq. (56) configuration (`arXiv:2506.12052`): `hidden_dim=512, proj_dim=128, use_bn=True`.
      SimCLR uses `l2_normalize=True`; VICReg and Barlow Twins use `l2_normalize=False`.
    """

    def __init__(
        self,
        in_channels: int = 4,
        embed_dim: int = 128,
        proj_dim: int = 64,
        hidden_dim: int | None = None,
        use_bn: bool = False,
        l2_normalize: bool = True,
    ) -> None:
        super().__init__()
        self.encoder = CSIEncoder(in_channels=in_channels, embed_dim=embed_dim)
        self.l2_normalize = l2_normalize
        h_dim = hidden_dim or embed_dim
        if use_bn:
            # Paper Eq. (56): g(z) = W2 * ReLU(BN(W1 * z))
            self.projector = nn.Sequential(
                nn.Linear(embed_dim, h_dim, bias=False),
                nn.BatchNorm1d(h_dim),
                nn.ReLU(inplace=True),
                nn.Linear(h_dim, proj_dim),
            )
        else:
            self.projector = nn.Sequential(
                nn.Linear(embed_dim, h_dim),
                nn.GELU(),
                nn.Linear(h_dim, proj_dim),
            )

    def encode(self, x: torch.Tensor) -> torch.Tensor:
        return self.encoder(x)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.encoder(x)
        z = self.projector(h)
        return F.normalize(z, dim=-1) if self.l2_normalize else z


class CSIAugmentor:
    """
    Stochastic Wi-Fi CSI domain augmentations for self-supervised two-view learning.
    Fixes per-batch shortcuts (Memo Sec. 5.3):
      1. Gain scaling is applied ONLY to amplitude channels (never phase channels).
      2. Temporal shift is sampled independently per sample and uses edge-clamped padding
         (no circular `torch.roll` wrap-around).
      3. Subcarrier band masking (and optional Paper Eq. 54 point masking) is sampled
         independently per sample in the batch.
      4. Small additive thermal RF Gaussian noise.
    """

    def __init__(
        self,
        noise_std: float = 0.05,
        scale_std: float = 0.12,
        max_time_shift: int = 5,
        subcarrier_mask_width: int = 6,
        point_mask_prob: float = 0.0,
        include_phase: bool | None = None,
    ) -> None:
        self.noise_std = noise_std
        self.scale_std = scale_std
        self.max_time_shift = max_time_shift
        self.subcarrier_mask_width = subcarrier_mask_width
        self.point_mask_prob = point_mask_prob
        self.include_phase = include_phase

    def augment_once(self, x: torch.Tensor) -> torch.Tensor:
        B, C, T, S = x.shape
        out = x.clone()
        has_phase = (C == 4) if self.include_phase is None else self.include_phase

        # 1. Per-sample edge-clamped temporal shift (no wrap-around)
        if self.max_time_shift > 0 and T > 2 * self.max_time_shift:
            shifts = torch.randint(
                -self.max_time_shift,
                self.max_time_shift + 1,
                (B, 1),
                device=x.device,
            )
            base_t = torch.arange(T, device=x.device).unsqueeze(0)  # (1, T)
            src_t = (base_t - shifts).clamp(0, T - 1)               # (B, T)
            gather_idx = src_t[:, None, :, None].expand(B, C, T, S)
            out = torch.gather(out, dim=2, index=gather_idx)

        # 2. Amplitude-only per-RX gain scaling (phase channels remain untouched)
        if self.scale_std > 0:
            if has_phase and C == 4:
                amp_scale = (
                    1.0 + torch.randn((B, 2, 1, 1), device=x.device, dtype=x.dtype) * self.scale_std
                ).clamp(0.7, 1.3)
                out[:, 0:1] = out[:, 0:1] * amp_scale[:, 0:1]
                out[:, 2:3] = out[:, 2:3] * amp_scale[:, 1:2]
            else:
                scale = (
                    1.0 + torch.randn((B, C, 1, 1), device=x.device, dtype=x.dtype) * self.scale_std
                ).clamp(0.7, 1.3)
                out = out * scale

        # 3. Per-sample random contiguous subcarrier band masking
        if self.subcarrier_mask_width > 0 and S > self.subcarrier_mask_width:
            widths = torch.randint(1, self.subcarrier_mask_width + 1, (B, 1), device=x.device)
            max_starts = (S - widths).clamp(min=1)
            starts = (torch.rand((B, 1), device=x.device) * max_starts.float()).long()
            s_idx = torch.arange(S, device=x.device).unsqueeze(0)  # (1, S)
            band_mask = (s_idx >= starts) & (s_idx < (starts + widths))  # (B, S)
            out = out.masked_fill(band_mask[:, None, None, :], 0.0)

        # 4. Optional random elementwise dropout/masking (Paper Eq. 54: p=0.1)
        if self.point_mask_prob > 0.0:
            drop_mask = torch.rand_like(out) < self.point_mask_prob
            out = out.masked_fill(drop_mask, 0.0)

        # 5. Small additive thermal RF Gaussian noise
        if self.noise_std > 0:
            out = out + torch.randn_like(out) * self.noise_std

        return out

    def __call__(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        return self.augment_once(x), self.augment_once(x)


def nt_xent_loss(z1: torch.Tensor, z2: torch.Tensor, temperature: float = 0.2) -> torch.Tensor:
    """
    Normalized Temperature-scaled Cross Entropy Loss (SimCLR NT-Xent)
    for L2-normalized positive pairs `(z1[i], z2[i])` across batch size `B`.
    """
    z1 = F.normalize(z1, dim=-1)
    z2 = F.normalize(z2, dim=-1)
    B = z1.shape[0]
    z = torch.cat([z1, z2], dim=0)  # (2B, D)
    sim = torch.matmul(z, z.T) / temperature  # (2B, 2B)

    diag_mask = torch.eye(2 * B, device=z.device, dtype=torch.bool)
    sim = sim.masked_fill(diag_mask, -1e9)

    pos_targets = torch.cat(
        [torch.arange(B, 2 * B, device=z.device), torch.arange(0, B, device=z.device)],
        dim=0,
    )
    return F.cross_entropy(sim, pos_targets)


def vicreg_loss(
    z1: torch.Tensor,
    z2: torch.Tensor,
    sim_coeff: float = 25.0,
    std_coeff: float = 25.0,
    cov_coeff: float = 1.0,
) -> torch.Tensor:
    """
    VICReg Loss (Bardes et al., ICLR 2022; surveyed in arXiv:2506.12052 Sec. VI-D4).
    Does NOT require negative pairs, making it resilient to small batch sizes on CPU.
    """
    B, D = z1.shape
    sim_loss = F.mse_loss(z1, z2)

    z1_c = z1 - z1.mean(dim=0, keepdim=True)
    z2_c = z2 - z2.mean(dim=0, keepdim=True)

    std_z1 = torch.sqrt(z1_c.var(dim=0, unbiased=False) + 1e-4)
    std_z2 = torch.sqrt(z2_c.var(dim=0, unbiased=False) + 1e-4)
    std_loss = 0.5 * (torch.mean(F.relu(1.0 - std_z1)) + torch.mean(F.relu(1.0 - std_z2)))

    denom = max(B - 1, 1)
    cov_z1 = (z1_c.T @ z1_c) / denom
    cov_z2 = (z2_c.T @ z2_c) / denom
    off_diag = ~torch.eye(D, device=z1.device, dtype=torch.bool)
    cov_loss = (cov_z1[off_diag].pow(2).sum() + cov_z2[off_diag].pow(2).sum()) / D

    return sim_coeff * sim_loss + std_coeff * std_loss + cov_coeff * cov_loss


def barlow_twins_loss(
    z1: torch.Tensor,
    z2: torch.Tensor,
    lambd: float = 5e-3,
) -> torch.Tensor:
    """
    Barlow Twins Loss (Zbontar et al., ICML 2021; surveyed in arXiv:2506.12052 Sec. VI-D3).
    Pushes the empirical cross-correlation matrix toward the identity without negative pairs.
    """
    B, D = z1.shape
    z1_norm = (z1 - z1.mean(dim=0, keepdim=True)) / (z1.std(dim=0, unbiased=False, keepdim=True) + 1e-4)
    z2_norm = (z2 - z2.mean(dim=0, keepdim=True)) / (z2.std(dim=0, unbiased=False, keepdim=True) + 1e-4)

    corr = (z1_norm.T @ z2_norm) / max(B, 1)  # (D, D)
    diag = torch.diagonal(corr)
    on_diag = (1.0 - diag).pow(2).sum()
    off_mask = ~torch.eye(D, device=z1.device, dtype=torch.bool)
    off_diag = corr[off_mask].pow(2).sum()
    return on_diag + lambd * off_diag


@torch.no_grad()
def recalibrate_bn(
    encoder: CSIEncoder,
    X_target_norm: np.ndarray,
    device: torch.device,
    batch_size: int = 32,
) -> None:
    """
    Label-free BatchNorm domain adaptation (Memo Sec. 4.3 & 5.3):
    Recomputes running mean/variance of `BatchNorm2d` layers in `encoder` using unlabeled
    target windows (cumulative moving average, zero gradient updates), then freezes back to `eval()`.
    """
    if len(X_target_norm) < 2:
        encoder.eval()
        return

    bn_layers: list[tuple[nn.BatchNorm2d, float | None]] = []
    encoder.eval()
    for m in encoder.modules():
        if isinstance(m, nn.BatchNorm2d):
            bn_layers.append((m, m.momentum))
            m.reset_running_stats()
            m.momentum = None  # exact cumulative average across batches
            m.train()

    n = len(X_target_norm)
    for start in range(0, n, batch_size):
        chunk = X_target_norm[start : start + batch_size]
        if len(chunk) < 2:
            continue
        xb = torch.from_numpy(chunk.astype(np.float32, copy=False)).to(device)
        _ = encoder(xb)

    for m, orig_mom in bn_layers:
        m.momentum = orig_mom
    encoder.eval()

