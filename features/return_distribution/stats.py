import numpy as np
from scipy.optimize import brentq
from scipy.special import gamma as spgamma
import scipy.stats as stat


class Stats:
    def __init__(self, X):
        '''
        X: Log Returns of an Asset
        '''
        X = np.asarray(X, dtype=float)
        X = X[np.isfinite(X)]
        if len(X) < 3:
            raise ValueError("At least 3 finite return observations are required.")
        self.X = X

        # Basic statistics
        self.mu = np.mean(X)                             # Population Mean
        self.sigma = np.std(X)                           # Population Standard Deviation
        if self.sigma <= 0:
            raise ValueError("Return series has zero variance.")
        self.x0 = np.median(X)                           # Median

        # scale measures
        self.b = np.mean(np.abs(X - self.x0))            # Laplace scale
        mad = np.median(np.abs(X - self.x0))             # Cauchy scale (MAD)
        self.gamma = mad if mad > 0 else max(self.b, 1e-12)
        self.kurt = stat.kurtosis(X, fisher=False)       # population kurtosis
        self.skew = stat.skew(X)                         # population skew

        # ---------- GED parameter estimation ----------

        def _ged_kurt(beta):
            return spgamma(5 / beta) * spgamma(1 / beta) / (spgamma(3 / beta) ** 2)

        min_beta, max_beta = 0.2, 20.0
        if self.kurt >= _ged_kurt(min_beta):
            self.beta = min_beta
        elif self.kurt <= _ged_kurt(max_beta):
            self.beta = max_beta
        else:
            self.beta = brentq(lambda beta: _ged_kurt(beta) - self.kurt, min_beta, max_beta)

        # Exact closed-form GED scale parameter matching population variance
        self.alpha = self.sigma * np.sqrt(spgamma(1 / self.beta) / spgamma(3 / self.beta))

        # ---------- PDFs ----------
        z = (X - self.mu) / self.sigma
        # Hyperbolic Secant
        self.HyperbolicSecant = (1 / (2*self.sigma)) * (1 / np.cosh(np.pi * z / 2))

        # Normal
        
        self.Normal = (1 / (np.sqrt(2*np.pi) * self.sigma)) * np.exp(-0.5 * z**2)

        # Cauchy
        self.Cauchy = (self.gamma / np.pi) / (
            (X - self.x0)**2 + self.gamma**2
        )

        # Laplace (centered at median)
        self.Laplace = (1 / (2*self.b)) * np.exp(
            -np.abs(X - self.x0) / self.b
        )

        # Generalized Error Distribution
        self.GeneralizedError = (
            self.beta / (2*self.alpha * spgamma(1/self.beta))
        ) * np.exp(
            - (np.abs(X - self.x0) / self.alpha) ** self.beta
        )

        # ---------- scipy MLE-fitted PDFs ----------

        # Logistic
        loc_log, scale_log = stat.logistic.fit(X)
        self.Logistic = stat.logistic.pdf(X, loc=loc_log, scale=scale_log)

        # Student's t
        df_t, loc_t, scale_t = stat.t.fit(X)
        self.StudentT = stat.t.pdf(X, df_t, loc=loc_t, scale=scale_t)

        # Johnson's SU
        a_jsu, b_jsu, loc_jsu, scale_jsu = stat.johnsonsu.fit(X)
        self.JohnsonSU = stat.johnsonsu.pdf(X, a_jsu, b_jsu, loc=loc_jsu, scale=scale_jsu)


def calculate_statistics(returns):
    stats_obj = Stats(returns) 
    return {
        'mean': stats_obj.mu * 100,  # Convert to percentage
        'median': stats_obj.x0 * 100,
        'std': stats_obj.sigma * 100,
        'vol_annual': stats_obj.sigma * np.sqrt(252) * 100,
        'skew': stats_obj.skew,
        'kurt': stats_obj.kurt,
        'min': float(np.min(stats_obj.X)) * 100,
        'max': float(np.max(stats_obj.X)) * 100,
        'p5': float(np.percentile(stats_obj.X, 5)) * 100,
        'p95': float(np.percentile(stats_obj.X, 95)) * 100,
        'stats_object': stats_obj  # Keep the object for plotting
    }