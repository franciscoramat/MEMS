"""Reproducibly measure the nearest resolved sidebands in the Fig. 6 ringdowns.

Run from any directory with the MEMS .venv active:
  python analyze_band_spacing.py [--repo C:/Main/Repos/MEMS] [--out .]

Uses the notebook's CH2 switch detection and Ringdown.reconstruct, then a fixed
Hann window [2, 16] ms after switch in all eight Fig. 6 records. A sideband is
accepted only if its peak prominence is >= 6 dB and its offset from the central
line is >= 2/T (first Hann null). No regression is fitted. The CSV records each
side separately; the plot's error bars show their half-range, not uncertainty.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from scipy import signal
from scipy.signal import find_peaks


COHERENCE_MS = {
    "1621": 26, "1623": 20, "1625": 50, "1638": 48,
    "1643": 37, "1647": 34, "1650": 18, "1651": 49,
    "1652": 43,
}
PANEL_ORDER = ["1651", "1623", "1621", "1638", "1643", "1647", "1650", "1652"]
WINDOW_S = (0.002, 0.016)
PROMINENCE_DB = 6.0
MIN_SIDE_LEVEL_DBC = -25.0
CENTRAL_BAND_HZ = (67.3e3, 67.7e3)


def find_switch_and_reconstruct(file: Path, ringdown_class):
    """Mirror cell 21's CH2 transition detection and reconstruction."""
    rd = ringdown_class(file)
    dt_raw = np.median(np.diff(rd.raw_time))
    n = max(1, round(0.001 / dt_raw))
    bins = rd.channel_2[:len(rd.channel_2) // n * n]
    rms = np.sqrt(np.mean(bins.reshape(-1, n) ** 2, axis=1))
    transition_bin = np.argmax(rms[:-3] - rms[3:])
    lo = transition_bin * n
    hi = min((transition_bin + 4) * n, len(rd.raw_time))
    nf = max(1, round(0.0001 / dt_raw))
    region = rd.channel_2[lo:hi]
    region = region[:len(region) // nf * nf]
    fine_rms = np.sqrt(np.mean(region.reshape(-1, nf) ** 2, axis=1))
    switch = lo + (np.argmax(fine_rms[:-1] - fine_rms[1:]) + 1) * nf
    return rd.reconstruct(rd.raw_time[switch], save=False)


def spectrum_for_record(file: Path, ringdown_class):
    rd = find_switch_and_reconstruct(file, ringdown_class)
    dt = np.median(np.diff(rd.time))
    start, stop = WINDOW_S
    mask = (rd.time >= start) & (rd.time < stop)
    x = rd.signal[mask]
    t = rd.time[mask]
    if len(x) < 3 or t[0] > start + 1.5 * dt or t[-1] < stop - 1.5 * dt:
        raise ValueError(f"{file.stem}: common [{start*1e3:g},{stop*1e3:g}] ms window unavailable")
    f, p = signal.periodogram(
        x, fs=1 / dt, window="hann", detrend="constant", scaling="spectrum"
    )
    band = (f >= 64.6e3) & (f <= 68.8e3)
    f, p = f[band], p[band]
    db = 10 * np.log10(np.maximum(p, np.finfo(float).tiny) / p.max())
    resolution = 2.0 / (stop - start)  # Hann first zero, conservative Rayleigh-like criterion
    min_bins = max(1, int(np.ceil(resolution / np.median(np.diff(f)))))
    peaks, props = find_peaks(db, prominence=PROMINENCE_DB, distance=min_bins)
    peak_prominence = dict(zip(peaks, props["prominences"], strict=True))

    central_candidates = [i for i in peaks if CENTRAL_BAND_HZ[0] <= f[i] <= CENTRAL_BAND_HZ[1]]
    if not central_candidates:
        raise ValueError(f"{file.stem}: no central peak in {CENTRAL_BAND_HZ[0]/1e3:.1f}–{CENTRAL_BAND_HZ[1]/1e3:.1f} kHz")
    center = max(central_candidates, key=lambda i: db[i])

    def nearest_side(sign):
        candidates = [i for i in peaks if sign * (f[i] - f[center]) >= resolution and db[i] >= MIN_SIDE_LEVEL_DBC]
        if not candidates:
            return None
        i = min(candidates, key=lambda j: abs(f[j] - f[center]))
        return (float(abs(f[i] - f[center])), float(peak_prominence[i]), float(f[i]))

    left, right = nearest_side(-1), nearest_side(+1)
    # Require both nearest sidebands for a uniform, symmetric spacing estimate.
    if left is None or right is None:
        spacing = None
    else:
        spacing = (left[0] + right[0]) / 2
    return {
        "frequency": f, "spectrum_db": db, "central_hz": float(f[center]),
        "central_db": float(db[center]), "central_prominence_db": float(peak_prominence[center]),
        "left": left, "right": right, "spacing_hz": spacing,
        "resolution_hz": resolution, "bin_hz": float(np.median(np.diff(f))),
        "window_samples": len(x),
    }


def test_single_tone_rejection():
    """Ensure the exact peak gates do not label Hann sidelobes as bands."""
    fs, duration = 5e6, WINDOW_S[1] - WINDOW_S[0]
    n = round(fs * duration)
    t = np.arange(n) / fs
    x = np.sin(2 * np.pi * (67.5e3 + 23.7) * t)
    f, p = signal.periodogram(x, fs=fs, window="hann", detrend="constant", scaling="spectrum")
    keep = (f >= 66.5e3) & (f <= 68.5e3)
    f, p = f[keep], p[keep]
    db = 10 * np.log10(np.maximum(p, np.finfo(float).tiny) / p.max())
    resolution = 2 / duration
    distance = max(1, int(np.ceil(resolution / np.median(np.diff(f)))))
    peaks, _ = find_peaks(db, prominence=PROMINENCE_DB, distance=distance)
    center_candidates = [i for i in peaks if CENTRAL_BAND_HZ[0] <= f[i] <= CENTRAL_BAND_HZ[1]]
    if not center_candidates:
        raise AssertionError("synthetic test failed to find its central tone")
    center = max(center_candidates, key=lambda i: db[i])
    false_sides = [i for i in peaks if abs(f[i] - f[center]) >= resolution and db[i] >= MIN_SIDE_LEVEL_DBC]
    if false_sides:
        raise AssertionError(f"pure-tone Hann sidelobes passed gates: {[(f[i], db[i]) for i in false_sides]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(r"C:\Main\Repos\MEMS"), help="MEMS checkout")
    parser.add_argument("--out", type=Path, default=Path("."), help="output directory")
    args = parser.parse_args()
    repo = args.repo.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    test_single_tone_rejection()
    print("Synthetic pure-tone check: no Hann sidelobes accepted.")
    sys.path.insert(0, str(repo))
    from Data import Ringdown

    data_dir = repo / "Mediciones" / "Ringdowns del 2-11"
    results = []
    for rid in PANEL_ORDER:
        file = data_dir / f"ringdown-02-11-{rid}.csv"
        if not file.is_file():
            raise FileNotFoundError(file)
        results.append((rid, spectrum_for_record(file, Ringdown)))

    csv_path = args.out / "sideband_spacing.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["record", "t_coh_ms_visual", "window_ms", "central_kHz", "left_sideband_kHz", "left_offset_Hz", "left_prominence_dB", "right_sideband_kHz", "right_offset_Hz", "right_prominence_dB", "mean_spacing_Hz", "effective_resolution_Hz", "fft_bin_Hz"])
        for rid, r in results:
            l, rr = r["left"], r["right"]
            writer.writerow([rid, COHERENCE_MS[rid], "2–16", r["central_hz"]/1e3,
                             None if l is None else l[2]/1e3, None if l is None else l[0], None if l is None else l[1],
                             None if rr is None else rr[2]/1e3, None if rr is None else rr[0], None if rr is None else rr[1],
                             r["spacing_hz"], r["resolution_hz"], r["bin_hz"]])

    accepted = [(rid, r) for rid, r in results if r["spacing_hz"] is not None]
    if not accepted:
        raise RuntimeError("No records have both sidebands resolved by the stated criterion")
    fig, ax = plt.subplots(figsize=(6.6, 4.4), layout="constrained")
    xs = np.array([COHERENCE_MS[rid] for rid, _ in accepted], dtype=float)
    ys = np.array([r["spacing_hz"] for _, r in accepted], dtype=float) / 1e3
    half_ranges = np.array([abs(r["left"][0] - r["right"][0]) / 2 for _, r in accepted]) / 1e3
    ax.errorbar(xs, ys, yerr=half_ranges, fmt="o", ms=5, capsize=3, color="#174A6E", ecolor="#174A6E", lw=1)


    ax.set(xlabel=r"$t_{\mathrm{coh}}$ [ms]", ylabel=r"$\Delta f$ [kHz]",
           xlim=(min(xs)-2, max(xs)+3), )
    ax.grid(True, color="0.88", lw=0.6)
    fig.savefig(args.out / "sideband_spacing_vs_coherence.pdf")

    fig2, axes = plt.subplots(2, 4, figsize=(10, 5.4), sharex=True, sharey=True, layout="constrained")
    for ax, (rid, r) in zip(axes.flat, results, strict=True):
        ax.plot(r["frequency"] / 1e3, r["spectrum_db"], color="#34495e", lw=.9)
        ax.axvline(r["central_hz"] / 1e3, color="#174A6E", lw=.8, ls="--")
        for side, color in ((r["left"], "#B64700"), (r["right"], "#B64700")):
            if side:
                ax.axvline(side[2] / 1e3, color=color, lw=.8, ls=":")
        ax.set_title(f"{rid}; $t_{{coh}}$≈{COHERENCE_MS[rid]} ms", fontsize=9)
        ax.set_xlim(66.5, 68.4)
        ax.set_ylim(-36, 2)
        ax.grid(True, color="0.9", lw=.5)
    axes[-1, 0].set_xlabel("Frequency [kHz]")
    axes[-1, 1].set_xlabel("Frequency [kHz]")
    axes[-1, 2].set_xlabel("Frequency [kHz]")
    axes[-1, 3].set_xlabel("Frequency [kHz]")
    axes[0, 0].set_ylabel("Relative power [dB]")
    axes[1, 0].set_ylabel("Relative power [dB]")
    fig2.suptitle("Common-window spectra: center (blue dashed), nearest accepted sidebands (orange dotted)")
    fig2.savefig(args.out / "candidate_spectra.pdf")

    for rid, r in results:
        print(f"{rid}: tcoh={COHERENCE_MS[rid]} ms, center={r['central_hz']/1e3:.4f} kHz, "
              f"left={None if r['left'] is None else round(r['left'][0])} Hz, "
              f"right={None if r['right'] is None else round(r['right'][0])} Hz, "
              f"mean={None if r['spacing_hz'] is None else round(r['spacing_hz'])} Hz; "
              f"prominences={None if r['left'] is None else round(r['left'][1],1)}/"
              f"{None if r['right'] is None else round(r['right'][1],1)} dB")
    print(f"Wrote {csv_path}, {args.out / 'sideband_spacing_vs_coherence.pdf'}, and {args.out / 'candidate_spectra.pdf'}")


if __name__ == "__main__":
    main()
