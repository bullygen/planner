"""Rectangular-channel averages of a Gaussian peak and its center/width derivatives."""
import numpy as np
from scipy.special import ndtr


def gaussian_channels(edges, center, sigma):
    """Peak-normalized line; edges, center and positive standard deviation use the same unit."""
    widths = np.diff(edges)
    lo, hi = (edges[:-1] - center) / sigma, (edges[1:] - center) / sigma
    # In the upper tail subtract survival probabilities to retain small positive integrals.
    mass = np.where(lo > 0, ndtr(-lo) - ndtr(-hi), ndtr(hi) - ndtr(lo))
    mean = np.sqrt(2 * np.pi) * sigma * mass / widths
    left, right = np.exp(-.5 * lo**2), np.exp(-.5 * hi**2)
    return mean, (left - right) / widths, mean / sigma + (lo * left - hi * right) / widths
