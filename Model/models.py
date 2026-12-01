"""
Neural network architectures for 1TX-2RX Wi-Fi CSI Sensing:
  1. `CSIEncoder`: Lightweight 2D CNN feature extractor over (Channels, Time, Subcarriers)
  2. `SupervisedCSICNN`: End-to-end supervised CNN classifier (Workflow 1)
  3. `SimCLRCSIModel`, `CSIAugmentor`, `nt_xent_loss`: Self-Supervised Contrastive
     pretraining on raw unlabeled CSI data (Workflow 2)
"""

from __future__ import annotations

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
    Self-Supervised Contrastive CSI Model (SimCLR-style) for raw unlabeled CSI.
    During pretraining, `forward` returns L2-normalized projection vectors `z`.
    Downstream classic classifiers use `encode(x)` (the backbone `CSIEncoder` output).
    """

    def __init__(
        self,
        in_channels: int = 4,
        embed_dim: int = 128,
        proj_dim: int = 64,
    ) -> None:
        super().__init__()
        self.encoder = CSIEncoder(in_channels=in_channels, embed_dim=embed_dim)
        self.projector = nn.Sequential(
            nn.Linear(embed_dim, embed_dim),
            nn.GELU(),
            nn.Linear(embed_dim, proj_dim),
        )

    def encode(self, x: torch.Tensor) -> torch.Tensor:
        return self.encoder(x)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.encoder(x)
        z = self.projector(h)
        return F.normalize(z, dim=-1)


class CSIAugmentor:
    """
    Stochastic Wi-Fi CSI domain augmentations for contrastive self-supervised learning.
    Generates two correlated views `(v1, v2)` of a batch `(B, C, T, S)` on-device.
    """

    def __init__(
        self,
        noise_std: float = 0.12,
        scale_std: float = 0.15,
        max_time_shift: int = 6,
        subcarrier_mask_width: int = 6,
    ) -> None:
        self.noise_std = noise_std
        self.scale_std = scale_std
        self.max_time_shift = max_time_shift
        self.subcarrier_mask_width = subcarrier_mask_width

    def augment_once(self, x: torch.Tensor) -> torch.Tensor:
        B, C, T, S = x.shape
        out = x.clone()

        # 1. Per-channel / per-RX random gain scaling (models AGC / path loss drift)
        scale = 1.0 + torch.randn((B, C, 1, 1), device=x.device, dtype=x.dtype) * self.scale_std
        out = out * scale.clamp(0.6, 1.4)

        # 2. Small circular temporal shift (packet window phase invariance)
        if self.max_time_shift > 0 and T > 2 * self.max_time_shift:
            shift = int(torch.randint(-self.max_time_shift, self.max_time_shift + 1, (1,)).item())
            if shift != 0:
                out = torch.roll(out, shifts=shift, dims=2)

        # 3. Random contiguous subcarrier band masking (frequency-selective fade invariance)
        if self.subcarrier_mask_width > 0 and S > self.subcarrier_mask_width:
            w = int(torch.randint(1, self.subcarrier_mask_width + 1, (1,)).item())
            s0 = int(torch.randint(0, S - w + 1, (1,)).item())
            out[:, :, :, s0 : s0 + w] = 0.0

        # 4. Additive thermal RF Gaussian noise
        if self.noise_std > 0:
            out = out + torch.randn_like(out) * self.noise_std

        return out

    def __call__(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        return self.augment_once(x), self.augment_once(x)


def nt_xent_loss(z1: torch.Tensor, z2: torch.Tensor, temperature: float = 0.2) -> torch.Tensor:
    """
    Normalized Temperature-scaled Cross Entropy Loss (SimCLR NT-Xent)
    for positive pairs `(z1[i], z2[i])` across batch size `B`.
    """
    B = z1.shape[0]
    z = torch.cat([z1, z2], dim=0)  # (2B, D), already L2-normalized
    sim = torch.matmul(z, z.T) / temperature  # (2B, 2B)

    # Mask out self-similarity on the diagonal
    diag_mask = torch.eye(2 * B, device=z.device, dtype=torch.bool)
    sim = sim.masked_fill(diag_mask, -1e9)

    # Positive pair index for i in [0..B-1] is i+B, and for i in [B..2B-1] is i-B
    pos_targets = torch.cat(
        [torch.arange(B, 2 * B, device=z.device), torch.arange(0, B, device=z.device)],
        dim=0,
    )
    return F.cross_entropy(sim, pos_targets)
