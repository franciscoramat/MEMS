import pyvisa
import matplotlib.pyplot as plt
import time
import numpy as np
from datetime import datetime
from pathlib import Path
from threading import Timer

from gf import GF
from li import LI
from sweeper import Sweeper
from oscilloscope import Oscilloscope

OUTPUTS = Path(r"C:\Users\franc\Documents\Codex\2026-11-26\trabaj-en-c-main-repos-mems-2\outputs")


def main():
    gf = None
    try:
        amplitude = 1.2
        points = 1_000_000
        window = 1

        rm = pyvisa.ResourceManager()

        gf = GF(rm.open_resource(
            "USB0::0x1AB1::0x0641::DG4E163251533::INSTR",
            timeout=5000
        ))

        lockin = LI(rm.open_resource(
            "ASRL5::INSTR",
            write_termination="\r",
            read_termination="\n",
            timeout=5000
        ))
        lockin.inst.flush(pyvisa.constants.BufferOperation.discard_read_buffer)

        osci = Oscilloscope(rm.open_resource(
            "USB0::0x0699::0x0408::C011271::INSTR",
            timeout=5000
        ))
        osci.vscale(3e-3)
        osci.vscale(100e-3, 2)
        osci.position(0, 2)
        osci.offset(0, 2)
        osci.tscale(window / 10)

        sweeper = Sweeper(gf, lockin)

        # Give each sweep save a unique name, including Sweeper's automatic
        # partial-data save on error, so existing files are never overwritten.
        sweep_stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        sweep_save_index = 0
        original_save = sweeper.save

        def save_sweep(filename=None, error=None):
            nonlocal sweep_save_index
            if filename is None:
                while True:
                    suffix = "" if sweep_save_index == 0 else f"-{sweep_save_index}"
                    candidate = f"stall-{sweep_stamp}{suffix}"
                    sweep_save_index += 1
                    if not Path(f"{candidate}.csv").exists() and not Path(f"{candidate}.png").exists():
                        filename = candidate
                        break
            return original_save(filename=filename, error=error)

        sweeper.save = save_sweep

        # Preselect the first frequency before the generator output is enabled.
        gf.set_f(62000)
        sweeper.run(
            start=62000,
            end=67400,
            N=55,
            amplitude=amplitude,
            direction="forwards",
            plotlive=True,
            stall=True
        )
        first_stage_data = list(sweeper.data)

        try:
            sweeper.run(
                start=67410,
                end=67490,
                N=9,
                amplitude=amplitude,
                direction="forwards",
                plotlive=True,
                stall=True
            )
        except (Exception, KeyboardInterrupt) as error:
            # Sweeper has already saved this stage's partial data. Save a
            # second, unified file containing both stages before re-raising.
            sweeper.data = first_stage_data + list(sweeper.data)
            sweeper.save(error=str(error))
            raise

        sweeper.data = first_stage_data + list(sweeper.data)
        sweeper.save()

        cutoff = Timer(0.4, gf.output, args=("OFF",))
        cutoff.start()
        osci.single(points=points)
        t, v = osci.extract()
        _, v2 = osci.extract(2)
        fig = osci.plot(t, v, v2)

        OUTPUTS.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%d-%m-%H%M%S")
        ringdown_stem = f"ringdown-{stamp}"
        serial = 1
        while (OUTPUTS / f"{ringdown_stem}.csv").exists() or Path(f"{ringdown_stem}.png").exists():
            ringdown_stem = f"ringdown-{stamp}-{serial}"
            serial += 1
        output_path = OUTPUTS / f"{ringdown_stem}.csv"
        with output_path.open("x", encoding="utf-8", newline="") as output_file:
            np.savetxt(
                output_file,
                np.column_stack((t, v, v2)),
                delimiter=",",
                header="Tiempo (s),CH1 (V),CH2 (V)",
                comments=""
            )
        fig.savefig(f"{ringdown_stem}.png")
        print(f"Single guardado: {output_path}")

        plt.ioff()
        plt.show()

    finally:
        if gf is not None:
            try:
                gf.output("OFF")
            except Exception as cleanup_error:
                print(f"Could not turn off signal generator: {cleanup_error}")


if __name__ == "__main__":
    main()


