"""
Classic ML Classifiers for Downstream Evaluation on Self-Supervised CSI Embeddings.

Implemented natively on NumPy + SciPy (no extra dependencies beyond the existing venv),
with clean dict serialization so checkpoints remain portable and `weights_only`-friendly:
  - `knn`: Cosine distance-weighted k-Nearest Neighbors
  - `logreg`: L2-regularized Multinomial Logistic Regression (L-BFGS-B)
  - `ridge`: Closed-form Ridge Linear Classifier
  - `gnb`: Gaussian Naive Bayes
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import numpy as np
from scipy.optimize import minimize
from scipy.special import softmax
import torch


class ClassicClassifier(ABC):
    """Base interface for classic classifiers operating on `(N, D)` embeddings."""

    name: str = "base"

    @abstractmethod
    def fit(self, X: np.ndarray, y: np.ndarray, num_classes: int | None = None) -> ClassicClassifier: ...

    @abstractmethod
    def predict_proba(self, X: np.ndarray) -> np.ndarray: ...

    def predict(self, X: np.ndarray) -> np.ndarray:
        return np.argmax(self.predict_proba(X), axis=1).astype(np.int64)

    @abstractmethod
    def state_dict(self) -> dict: ...

    @classmethod
    @abstractmethod
    def from_state_dict(cls, state: dict) -> ClassicClassifier: ...


class KNNClassifier(ClassicClassifier):
    """Distance-weighted Cosine k-NN Classifier (standard SSL k-NN probe)."""

    name = "knn"

    def __init__(self, k: int = 5) -> None:
        self.k = k
        self.X_train: np.ndarray | None = None
        self.y_train: np.ndarray | None = None
        self.num_classes: int = 0

    @staticmethod
    def _l2_norm(X: np.ndarray) -> np.ndarray:
        norms = np.linalg.norm(X, axis=1, keepdims=True)
        return X / np.maximum(norms, 1e-8)

    def fit(self, X: np.ndarray, y: np.ndarray, num_classes: int | None = None) -> KNNClassifier:
        self.X_train = self._l2_norm(X.astype(np.float32))
        self.y_train = y.astype(np.int64)
        self.num_classes = max(int(y.max()) + 1, int(num_classes or 0))
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        assert self.X_train is not None and self.y_train is not None
        Xn = self._l2_norm(X.astype(np.float32))
        sim = Xn @ self.X_train.T  # Cosine similarity in [-1, 1], shape (N, N_train)
        k_eff = min(self.k, self.X_train.shape[0])

        top_idx = np.argpartition(-sim, kth=k_eff - 1, axis=1)[:, :k_eff]
        row_idx = np.arange(Xn.shape[0])[:, None]
        top_sim = sim[row_idx, top_idx]
        top_lbl = self.y_train[top_idx]

        # Temperature-sharpened cosine weights
        weights = np.exp((top_sim - top_sim.max(axis=1, keepdims=True)) / 0.1)
        probs = np.zeros((Xn.shape[0], self.num_classes), dtype=np.float32)
        for j in range(k_eff):
            np.add.at(probs, (np.arange(Xn.shape[0]), top_lbl[:, j]), weights[:, j])
        probs /= np.maximum(probs.sum(axis=1, keepdims=True), 1e-8)
        return probs

    def state_dict(self) -> dict:
        assert self.X_train is not None and self.y_train is not None
        return {
            "type": self.name,
            "k": self.k,
            "num_classes": self.num_classes,
            "X_train": self.X_train.tolist(),
            "y_train": self.y_train.tolist(),
        }

    @classmethod
    def from_state_dict(cls, state: dict) -> KNNClassifier:
        obj = cls(k=int(state["k"]))
        obj.num_classes = int(state["num_classes"])
        obj.X_train = np.array(state["X_train"], dtype=np.float32)
        obj.y_train = np.array(state["y_train"], dtype=np.int64)
        return obj


class LogisticRegressionClassifier(ClassicClassifier):
    """Standardized L2-regularized Multinomial Logistic Regression via SciPy L-BFGS-B."""

    name = "logreg"

    def __init__(self, reg_c: float = 1.0, max_iter: int = 300) -> None:
        self.reg_c = reg_c
        self.max_iter = max_iter
        self.mean: np.ndarray | None = None
        self.std: np.ndarray | None = None
        self.W: np.ndarray | None = None  # (D, K)
        self.b: np.ndarray | None = None  # (K,)

    def _standardize(self, X: np.ndarray) -> np.ndarray:
        assert self.mean is not None and self.std is not None
        return (X - self.mean) / self.std

    def fit(self, X: np.ndarray, y: np.ndarray, num_classes: int | None = None) -> LogisticRegressionClassifier:
        X64 = X.astype(np.float64)
        self.mean = X64.mean(axis=0, keepdims=True)
        self.std = np.where(X64.std(axis=0, keepdims=True) < 1e-7, 1.0, X64.std(axis=0, keepdims=True))
        Xs = self._standardize(X64)

        N, D = Xs.shape
        K = max(int(y.max()) + 1, int(num_classes or 0))
        Y_onehot = np.eye(K, dtype=np.float64)[y]
        l2_lambda = 1.0 / max(self.reg_c * N, 1e-8)

        def loss_and_grad(params: np.ndarray) -> tuple[float, np.ndarray]:
            W = params[: D * K].reshape(D, K)
            b = params[D * K :]
            logits = Xs @ W + b
            probs = softmax(logits, axis=1)
            log_probs = logits - np.log(np.sum(np.exp(logits - logits.max(axis=1, keepdims=True)), axis=1, keepdims=True)) - logits.max(axis=1, keepdims=True)
            ce_loss = -np.sum(Y_onehot * log_probs) / N
            reg_loss = 0.5 * l2_lambda * np.sum(W * W)

            diff = (probs - Y_onehot) / N
            grad_W = Xs.T @ diff + l2_lambda * W
            grad_b = diff.sum(axis=0)
            return float(ce_loss + reg_loss), np.concatenate([grad_W.ravel(), grad_b])

        init_params = np.zeros(D * K + K, dtype=np.float64)
        res = minimize(
            loss_and_grad,
            init_params,
            jac=True,
            method="L-BFGS-B",
            options={"maxiter": self.max_iter},
        )
        self.W = res.x[: D * K].reshape(D, K).astype(np.float32)
        self.b = res.x[D * K :].astype(np.float32)
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        assert self.W is not None and self.b is not None
        Xs = self._standardize(X.astype(np.float64)).astype(np.float32)
        logits = Xs @ self.W + self.b
        return softmax(logits, axis=1).astype(np.float32)

    def state_dict(self) -> dict:
        assert self.mean is not None and self.std is not None and self.W is not None and self.b is not None
        return {
            "type": self.name,
            "reg_c": self.reg_c,
            "mean": self.mean.tolist(),
            "std": self.std.tolist(),
            "W": self.W.tolist(),
            "b": self.b.tolist(),
        }

    @classmethod
    def from_state_dict(cls, state: dict) -> LogisticRegressionClassifier:
        obj = cls(reg_c=float(state["reg_c"]))
        obj.mean = np.array(state["mean"], dtype=np.float64)
        obj.std = np.array(state["std"], dtype=np.float64)
        obj.W = np.array(state["W"], dtype=np.float32)
        obj.b = np.array(state["b"], dtype=np.float32)
        return obj


class RidgeClassifier(ClassicClassifier):
    """Closed-form L2 Ridge Linear Classifier on standardized embeddings (uses fast SVD when D > N)."""

    name = "ridge"

    def __init__(self, alpha: float = 1.0) -> None:
        self.alpha = alpha
        self.mean: np.ndarray | None = None
        self.std: np.ndarray | None = None
        self.W: np.ndarray | None = None
        self.b: np.ndarray | None = None

    def fit(self, X: np.ndarray, y: np.ndarray, num_classes: int | None = None) -> RidgeClassifier:
        X64 = X.astype(np.float64)
        self.mean = X64.mean(axis=0, keepdims=True)
        raw_std = X64.std(axis=0, keepdims=True)
        self.std = np.where(raw_std < 1e-7, 1.0, raw_std)
        Xs = (X64 - self.mean) / self.std

        N, D = Xs.shape
        K = max(int(y.max()) + 1, int(num_classes or 0))
        Y = np.eye(K, dtype=np.float64)[y]
        y_mean = Y.mean(axis=0)
        Y_centered = Y - y_mean

        if D > N:
            U, s, Vt = np.linalg.svd(Xs, full_matrices=False)
            factors = s / (s ** 2 + self.alpha)
            self.W = ((Vt.T * factors[None, :]) @ (U.T @ Y_centered)).astype(np.float32)
        else:
            A = Xs.T @ Xs + self.alpha * np.eye(D, dtype=np.float64)
            self.W = np.linalg.solve(A, Xs.T @ Y_centered).astype(np.float32)
        self.b = y_mean.astype(np.float32)
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        assert self.mean is not None and self.std is not None and self.W is not None and self.b is not None
        Xs = ((X.astype(np.float64) - self.mean) / self.std).astype(np.float32)
        scores = Xs @ self.W + self.b
        return softmax(scores, axis=1).astype(np.float32)

    def state_dict(self) -> dict:
        assert self.mean is not None and self.std is not None and self.W is not None and self.b is not None
        return {
            "type": self.name,
            "alpha": self.alpha,
            "mean": torch.from_numpy(self.mean.astype(np.float32)),
            "std": torch.from_numpy(self.std.astype(np.float32)),
            "W": torch.from_numpy(self.W.astype(np.float32)),
            "b": torch.from_numpy(self.b.astype(np.float32)),
        }

    @classmethod
    def from_state_dict(cls, state: dict) -> RidgeClassifier:
        obj = cls(alpha=float(state["alpha"]))
        obj.mean = np.asarray(state["mean"], dtype=np.float64)
        obj.std = np.asarray(state["std"], dtype=np.float64)
        obj.W = np.asarray(state["W"], dtype=np.float32)
        obj.b = np.asarray(state["b"], dtype=np.float32)
        return obj


class RidgeCVClassifier(RidgeClassifier):
    """
    L2 Ridge Classifier with exact Leave-One-Out (LOO) regularization (`alpha`) selection
    via compact SVD — the standard linear head paired with MiniROCKET (Dempster et al., 2021).
    """

    name = "ridgecv"

    def __init__(self, alphas: tuple[float, ...] | np.ndarray | None = None) -> None:
        super().__init__(alpha=1.0)
        self.alphas = (
            np.asarray(alphas, dtype=np.float64)
            if alphas is not None
            else np.logspace(-3, 3, 10, dtype=np.float64)
        )

    def fit(self, X: np.ndarray, y: np.ndarray, num_classes: int | None = None) -> RidgeCVClassifier:
        X64 = X.astype(np.float64)
        self.mean = X64.mean(axis=0, keepdims=True)
        raw_std = X64.std(axis=0, keepdims=True)
        self.std = np.where(raw_std < 1e-7, 1.0, raw_std)
        Xs = (X64 - self.mean) / self.std

        N, _ = Xs.shape
        K = max(int(y.max()) + 1, int(num_classes or 0))
        Y = np.eye(K, dtype=np.float64)[y]
        y_mean = Y.mean(axis=0)
        Y_centered = Y - y_mean

        U, s, Vt = np.linalg.svd(Xs, full_matrices=False)
        s2 = s ** 2
        U2 = U ** 2
        UtY = U.T @ Y_centered  # (r, K)

        best_alpha = float(self.alphas[0])
        best_loo_mse = float("inf")
        for alpha in self.alphas:
            shrink = s2 / (s2 + alpha)
            Yhat_c = U @ (shrink[:, None] * UtY)
            h = (1.0 / max(N, 1)) + U2 @ shrink  # exact leverage including intercept
            denom = np.maximum(1.0 - h[:, None], 1e-8)
            loo_mse = float(np.mean(((Y_centered - Yhat_c) / denom) ** 2))
            if loo_mse < best_loo_mse:
                best_loo_mse = loo_mse
                best_alpha = float(alpha)

        self.alpha = best_alpha
        factors = s / (s2 + best_alpha)
        self.W = ((Vt.T * factors[None, :]) @ UtY).astype(np.float32)
        self.b = y_mean.astype(np.float32)
        return self

    @classmethod
    def from_state_dict(cls, state: dict) -> RidgeCVClassifier:
        obj = cls()
        obj.alpha = float(state["alpha"])
        obj.mean = np.asarray(state["mean"], dtype=np.float64)
        obj.std = np.asarray(state["std"], dtype=np.float64)
        obj.W = np.asarray(state["W"], dtype=np.float32)
        obj.b = np.asarray(state["b"], dtype=np.float32)
        return obj


class GaussianNBClassifier(ClassicClassifier):
    """Gaussian Naive Bayes Classifier."""

    name = "gnb"

    def __init__(self, var_smoothing: float = 1e-3) -> None:
        self.var_smoothing = var_smoothing
        self.priors: np.ndarray | None = None
        self.theta: np.ndarray | None = None  # (K, D)
        self.var: np.ndarray | None = None    # (K, D)

    def fit(self, X: np.ndarray, y: np.ndarray, num_classes: int | None = None) -> GaussianNBClassifier:
        X64 = X.astype(np.float64)
        K = max(int(y.max()) + 1, int(num_classes or 0))
        D = X64.shape[1]
        eps = self.var_smoothing * float(np.var(X64, axis=0).max() + 1e-9)

        priors = np.zeros(K, dtype=np.float64)
        theta = np.zeros((K, D), dtype=np.float64)
        var = np.ones((K, D), dtype=np.float64)

        for c in range(K):
            Xc = X64[y == c]
            if len(Xc) == 0:
                priors[c] = 1e-8
                continue
            priors[c] = len(Xc) / len(X64)
            theta[c] = Xc.mean(axis=0)
            var[c] = Xc.var(axis=0) + eps

        self.priors = priors
        self.theta = theta
        self.var = var
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        assert self.priors is not None and self.theta is not None and self.var is not None
        X64 = X.astype(np.float64)[:, None, :]  # (N, 1, D)
        log_lik = -0.5 * np.sum(
            np.log(2.0 * np.pi * self.var[None, :, :])
            + ((X64 - self.theta[None, :, :]) ** 2) / self.var[None, :, :],
            axis=2,
        )
        joint_log = log_lik + np.log(np.maximum(self.priors[None, :], 1e-12))
        return softmax(joint_log, axis=1).astype(np.float32)

    def state_dict(self) -> dict:
        assert self.priors is not None and self.theta is not None and self.var is not None
        return {
            "type": self.name,
            "var_smoothing": self.var_smoothing,
            "priors": self.priors.tolist(),
            "theta": self.theta.tolist(),
            "var": self.var.tolist(),
        }

    @classmethod
    def from_state_dict(cls, state: dict) -> GaussianNBClassifier:
        obj = cls(var_smoothing=float(state["var_smoothing"]))
        obj.priors = np.array(state["priors"], dtype=np.float64)
        obj.theta = np.array(state["theta"], dtype=np.float64)
        obj.var = np.array(state["var"], dtype=np.float64)
        return obj


REGISTRY: dict[str, type[ClassicClassifier]] = {
    KNNClassifier.name: KNNClassifier,
    LogisticRegressionClassifier.name: LogisticRegressionClassifier,
    RidgeClassifier.name: RidgeClassifier,
    RidgeCVClassifier.name: RidgeCVClassifier,
    GaussianNBClassifier.name: GaussianNBClassifier,
}


def build_classic_classifier(name: str) -> ClassicClassifier:
    key = name.lower()
    if key not in REGISTRY:
        raise ValueError(f"Unknown classic classifier '{name}'. Available: {list(REGISTRY)}")
    return REGISTRY[key]()


def load_classic_classifier(state: dict) -> ClassicClassifier:
    cls_type = state["type"]
    if cls_type not in REGISTRY:
        raise ValueError(f"Unsupported serialized classifier type '{cls_type}'.")
    return REGISTRY[cls_type].from_state_dict(state)
