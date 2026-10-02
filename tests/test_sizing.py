"""Size presets and drawdown scaling (orderflow/sizing.py), and that both bots
accept the new flags."""
import subprocess
import sys

from orderflow.sizing import dd_factor, preset

# presets, per 25k and scaled
assert preset("trial", 25000) == (175.0, 0.4, False)
assert preset("challenge", 25000) == (700.0, 2.4, True)
assert preset("funded", 25000) == (500.0, 1.6, True)
assert preset("funded", 10000) == (200.0, 0.64, True)
assert preset("challenge", 100000) == (2800.0, 9.6, True)
# drawdown factor: full at/above start, linear to the floor, never below 0.25
assert dd_factor(25000, 25000) == 1.0 and dd_factor(26000, 25000) == 1.0
assert abs(dd_factor(23750, 25000) - 0.5) < 1e-9          # halfway to the -10% floor
assert dd_factor(22600, 25000) == 0.25 and dd_factor(20000, 25000) == 0.25
# same rule as the simulator: k = (eq% + 10) / 10
for eq_pct in (-9.0, -5.0, -1.0, 0.0, 3.0):
    sim = max(0.25, min(1.0, (eq_pct + 10.0) / 10.0))
    assert abs(dd_factor(25000 * (1 + eq_pct / 100), 25000) - sim) < 1e-9
# both bots parse the new flags
for script in ("run_mt5_l2.py", "run_mt5_btm.py"):
    out = subprocess.run([sys.executable, script, "--help"], capture_output=True, text=True).stdout
    assert "--mode" in out and "--dd-scale" in out, script
print("sizing passed - presets, drawdown factor == simulator rule, bots accept --mode / --dd-scale")
