from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import matplotlib as mpl
import matplotlib.patheffects as path_effects
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw
import numpy as np
from scipy.optimize import curve_fit
from Data import Ringdown

REPO = Path(r"C:\Main\Repos\MEMS")
FIGDIR = REPO / "Figuras_paper"
BASE_PDF = FIGDIR / "ringdown_1625_four_panel_grid.pdf"
FINAL_PDF = FIGDIR / "ringdown_1625_four_panel_final.pdf"
FINAL_PNG = FIGDIR / "ringdown_1625_four_panel_final.png"
RECORD = REPO / "Mediciones" / "Ringdowns del 2-11" / "ringdown-02-11-1625.csv"
PDFTOPPM = Path(r"C:\texlive\2025\bin\windows\pdftoppm.exe")
LATEXMK = Path(r"C:\texlive\2025\bin\windows\latexmk.exe")
MM = 1 / 25.4
INK, ACCENT, FIT, MUTED = "#252A2D", "#24527A", "#9F3E29", "#B6C0C2"
PAPER_STYLE = {
    "font.family": "serif",
    "font.serif": ["STIX Two Text", "STIXGeneral", "DejaVu Serif"],
    "mathtext.fontset": "stix",
    "font.size": 9.5,
    "axes.labelsize": 9.5,
    "axes.linewidth": 1.25,
    "axes.grid": False,
    "axes.facecolor": "white",
    "figure.facecolor": "white",
    "xtick.labelsize": 9.5,
    "ytick.labelsize": 9.5,
    "xtick.direction": "in",
    "ytick.direction": "in",
    "xtick.major.size": 4.5,
    "ytick.major.size": 4.5,
    "xtick.major.width": 1.1,
    "ytick.major.width": 1.1,
    "legend.fontsize": 7.0,
    "legend.frameon": False,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
}

def style_axis(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(which="both", top=False, right=False, colors=INK)
    ax.xaxis.label.set_color(INK)
    ax.yaxis.label.set_color(INK)

def analyze_ringdown(rd):
    """Return the envelope and spectral-ridge exponential fits without writing files."""
    time_ms = rd.time * 1e3
    fit_display_mask = rd.time >= rd.decay_start_time

    # Recover A and C from Data.py's stored fit_curve; do not fit or redraw panel (b).
    amp_fit_mask = rd.fit_mask
    amp_reference = rd.decay_start_time
    lambda_A = rd.damping
    amp_elapsed = rd.time[amp_fit_mask] - amp_reference
    amp_exponential = np.exp(-lambda_A * amp_elapsed)
    amp_A, amp_C = np.linalg.lstsq(
        np.column_stack((amp_exponential, np.ones_like(amp_exponential))),
        rd.fit_curve[amp_fit_mask], rcond=None,
    )[0]
    amp_data_mask = amp_fit_mask & (rd.envelope > amp_C)
    amp_t = rd.time[amp_data_mask]
    amp = rd.envelope[amp_data_mask]
    amp_log = np.log((amp - amp_C) / amp_A)

    # Track the maximum of the central spectral component and fit its independent
    # asymptotic exponential model, using the same STFT/data limits as cell 27.
    spec_t = rd.spectrogram_time
    frequency = rd.spectrogram_frequency
    power = rd.spectrogram_power
    frequency_rows = (frequency >= 64.6e3) & (frequency <= 68.8e3)
    freq_in_band = frequency[frequency_rows]
    power_in_band = power[frequency_rows]
    central_hz = freq_in_band[np.argmax(power_in_band, axis=0)]
    envelope_at_spec = np.interp(spec_t, rd.time, rd.envelope)
    full_stft = spec_t <= rd.time[-1] - .010
    track_valid = full_stft & (envelope_at_spec >= rd.noise_limit)
    tail_mask = track_valid & (spec_t >= .180) & (spec_t <= .190)
    f_infinity = float(np.median(central_hz[tail_mask]))
    fit_start, fit_stop = .060, .144
    frequency_fit_mask = track_valid & (spec_t >= fit_start) & (spec_t <= fit_stop)
    freq_t = spec_t[frequency_fit_mask]
    freq_y = central_hz[frequency_fit_mask]
    def frequency_model(t, amplitude, rate):
        return f_infinity + amplitude * np.exp(-rate * (t - fit_start))
    frequency_params, frequency_cov = curve_fit(
        frequency_model, freq_t, freq_y,
        p0=(freq_y[0] - f_infinity, 28.0),
        bounds=([0, 0], [1e4, 200]), maxfev=30000,
    )
    frequency_A, lambda_f = frequency_params
    rate_ratio = lambda_f / lambda_A
    freq_log = np.log((freq_y - f_infinity) / frequency_A)

    return locals().copy()


if __name__ in {"__main__", "<run_path>"}:
    # Preserve both CLI and runpy.run_path entry points. Module imports expose
    # analyze_ringdown without generating or overwriting paper artifacts.
    rd = Ringdown(RECORD)
    rd.reconstruct(0.0, save=False).analyze(
        (63e3, 70e3), decay_start_time=.050,
        noise_bands=((60e3, 63e3), (70e3, 75e3)),
    )
    globals().update(analyze_ringdown(rd))

    # Page geometry is measured from the untouched original PDF; panel (c)'s
    # axes bbox was measured from its 300 dpi raster. (a)-(c) are not replotted.
    pdfinfo = subprocess.check_output(["pdfinfo", str(BASE_PDF)], text=True)
    page = re.search(r"Page size:\s+([0-9.]+) x ([0-9.]+) pts", pdfinfo)
    if not page:
        raise RuntimeError("Could not read the original 2x2 PDF page size")
    page_w_pt, page_h_pt = map(float, page.groups())
    page_w_in, page_h_in = page_w_pt / 72, page_h_pt / 72
    page_w_mm = page_w_pt * 25.4 / 72

    # These positions align with the original page's panel (c) and the existing
    # lower-right (d) slot. The original PDF is inserted intact as the background.
    panel_c = (144 / 2119, 1 - 1200 / 1316, (1014 - 144) / 2119, (1200 - 725) / 1316)
    panel_d = (1184 / 2119, 1 - 1200 / 1316, 870 / 2119, (1200 - 725) / 1316)

    workdir = Path(tempfile.mkdtemp(prefix="MEMS-ringdown-overlay-"))
    base_prefix = workdir / "original"
    subprocess.run(
        [str(PDFTOPPM), "-f", "1", "-l", "1", "-singlefile", "-png", "-r", "400", str(BASE_PDF), str(base_prefix)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    base_png = base_prefix.with_suffix(".png")
    with Image.open(base_png) as source_page:
        base_image = source_page.convert("RGBA")
    overlay_dpi = base_image.width / page_w_in
    with mpl.rc_context(PAPER_STYLE):
        overlay = plt.figure(figsize=(page_w_in, page_h_in), dpi=overlay_dpi)
        overlay.patch.set_alpha(0)
        # Clear only the original lower-right content, keeping all of (a)-(c) intact.
        whiteout = overlay.add_axes((.49, 0, .51, .53), zorder=1, facecolor="white")
        whiteout.set_xticks([])
        whiteout.set_yticks([])
        for spine in whiteout.spines.values():
            spine.set_visible(False)
        whiteout.patch.set_visible(True)

        # (c) Transparent line/fit overlay on the original spectrogram artwork.
        ax_c_overlay = overlay.add_axes(panel_c, zorder=2, facecolor="none")
        ax_c_overlay.set_axis_off()
        ax_c_overlay.set_xlim(0, time_ms[-1])
        ax_c_overlay.set_ylim(* (np.asarray(rd.spectrogram_frequency_limits) * 1e-3))
        ridge = track_valid & (spec_t <= .190)
        ridge_line, = ax_c_overlay.plot(
            spec_t[ridge] * 1e3, central_hz[ridge] * 1e-3,
            color="white", lw=1.2, zorder=5, label="Central ridge (data)",
        )
        ridge_line.set_path_effects([
            path_effects.Stroke(linewidth=2.5, foreground=INK),
            path_effects.Normal(),
        ])
        fit_line, = ax_c_overlay.plot(
            np.linspace(fit_start, fit_stop, 200) * 1e3,
            frequency_model(np.linspace(fit_start, fit_stop, 200), *frequency_params) * 1e-3,
            color=FIT, lw=1.15, ls=(0, (4, 2)), zorder=6,
            label=rf"Exponential fit ($\lambda_f={lambda_f:.1f}$ s$^{{-1}}$)",
        )
        fit_line.set_path_effects([
            path_effects.Stroke(linewidth=2.6, foreground="white"),
            path_effects.Normal(),
        ])
        ax_c_overlay.legend(
            loc="lower left", fontsize=6.2, frameon=True, framealpha=.9,
            facecolor="white", edgecolor="none", borderpad=.25,
            handlelength=1.25, labelspacing=.2,
        )

        # (d) The only newly drawn panel: two model linearizations on common CSV time.
        ax_d = overlay.add_axes(panel_d, zorder=3, facecolor="white")
        amp_line_t = np.linspace(amp_reference, rd.time[amp_fit_mask][-1], 240)
        amp_display_step = max(1, len(amp_t) // 1000)
        freq_line_t = np.linspace(fit_start, fit_stop, 200)
        ax_d.axvspan(60, 144, color="#E8ECEF", alpha=.45, zorder=0)
        ax_d.plot(
            amp_t[::amp_display_step] * 1e3, amp_log[::amp_display_step],
            linestyle="none", marker="o", markersize=2.0, color=ACCENT,
            alpha=.75, label="Envelope: data",
        )
        ax_d.plot(
            amp_line_t * 1e3, -lambda_A * (amp_line_t - amp_reference),
            color=ACCENT, lw=1.1, ls=(0, (4, 2)), zorder=3,
            label=rf"Envelope: fit ($\lambda_A={lambda_A:.1f}$ s$^{{-1}}$)",
        )
        ax_d.plot(
            freq_t * 1e3, freq_log, linestyle="none", marker="s",
            markersize=3.0, color=FIT, alpha=.9, label="Center frequency: data",
        )
        ax_d.plot(
            freq_line_t * 1e3, -lambda_f * (freq_line_t - fit_start),
            color=FIT, lw=1.1, ls=(0, (4, 2)), zorder=3,
            label=rf"Frequency: fit ($\lambda_f={lambda_f:.1f}$ s$^{{-1}}$)",
        )
        ax_d.set(
            xlabel="Time from release (ms)",
            ylabel="Logarithm (dimensionless)",
            xlim=(0, time_ms[-1]),
        )
        style_axis(ax_d)
        ax_d.set_xticks([0, 50, 100, 150, 200])
        all_log = np.concatenate((amp_log, freq_log))
        ax_d.set_ylim(min(-.15, float(np.nanmin(all_log)) - .15), .65)
        ax_d.text(-.12, 1.04, "(d)", transform=ax_d.transAxes,
                  ha="left", va="bottom", fontweight="bold", clip_on=False)
        ax_d.legend(
            loc="upper right", ncol=2, fontsize=6.1, frameon=True,
            framealpha=.92, facecolor="white", edgecolor="none",
            borderpad=.25, handlelength=1.25, columnspacing=.9,
            labelspacing=.25,
        )
        ax_d.text(.03, .65, rf"$|m_f/m_A|={rate_ratio:.2f}$",
                  transform=ax_d.transAxes, fontsize=7.5,
                  ha="left", va="top", color=INK,
                  bbox={"facecolor":"white", "edgecolor":"none", "pad":1})

        overlay_png = workdir / "overlay.png"
        with mpl.rc_context({"savefig.bbox": None, "savefig.pad_inches": 0,
                             "savefig.transparent": False}):
            overlay.savefig(overlay_png, format="png", dpi=overlay_dpi,
                            bbox_inches=None, transparent=True)
        plt.close(overlay)

    # Composite the unchanged original page pixels with the new transparent c/d
    # layer, then package that 400 dpi page at the original physical PDF size.
    with Image.open(overlay_png) as layer_page:
        layer = layer_page.convert("RGBA")
    if layer.size != base_image.size:
        layer = layer.resize(base_image.size, Image.Resampling.BICUBIC)
    # Explicitly erase the original (d) raster region. This avoids PDF-renderer
    # remnants under the replacement axes. Coordinates match panel_d in page space.
    draw = ImageDraw.Draw(base_image)
    x0 = round(panel_d[0] * base_image.width)
    y0 = round((1 - panel_d[1] - panel_d[3]) * base_image.height)
    x1 = round((panel_d[0] + panel_d[2]) * base_image.width)
    y1 = round((1 - panel_d[1]) * base_image.height)
    draw.rectangle((round(.482 * base_image.width), y0, base_image.width, base_image.height), fill="white")
    composite = Image.alpha_composite(base_image, layer).convert("RGB")
    composite.save(FINAL_PNG, dpi=(400, 400))
    with mpl.rc_context({"savefig.bbox": None, "savefig.pad_inches": 0,
                         "savefig.facecolor": "white", "savefig.transparent": False}):
        final_figure = plt.figure(figsize=(page_w_in, page_h_in), dpi=overlay_dpi)
        final_ax = final_figure.add_axes((0, 0, 1, 1))
        final_ax.imshow(composite, origin="upper", aspect="auto", interpolation="none")
        final_ax.set_axis_off()
        final_figure.savefig(FINAL_PDF, format="pdf", dpi=overlay_dpi,
                             bbox_inches=None, pad_inches=0, facecolor="white")
        plt.close(final_figure)
    print(f"Original panels (a)-(c) retained from {BASE_PDF.name}; only (c) overlay and panel (d) changed.")
    print(f"f_inf={f_infinity/1e3:.3f} kHz; lambda_A={lambda_A:.3f} 1/s; lambda_f={lambda_f:.3f} 1/s; ratio={rate_ratio:.3f}.")
    print(f"final_png={FINAL_PNG}")
