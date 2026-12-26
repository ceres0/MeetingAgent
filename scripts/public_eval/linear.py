"""Small regularized baseline for public offline experiments only."""


def logistic(rows, targets):
    import numpy as np

    x = np.asarray([[1.0, *v] for v in rows], dtype=float)
    y = np.asarray(list(targets), dtype=float)
    # IRLS for L2-regularized logistic regression. Exclude the intercept from shrinkage.
    penalty = 2 * np.eye(x.shape[1])
    penalty[0, 0] = 0
    beta = np.zeros(x.shape[1])
    for _ in range(24):
        p = 1 / (1 + np.exp(-np.clip(x @ beta, -32, 32)))
        step = np.linalg.solve(
            x.T @ ((p * (1 - p))[:, None] * x) + penalty, x.T @ (p - y) + penalty @ beta
        )
        beta -= step
        if abs(step).max() < 1e-8:
            break
    return [round(float(v), 7) for v in beta]
