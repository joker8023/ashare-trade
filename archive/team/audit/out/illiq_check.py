import sys
sys.path.insert(0, "team")
sys.path.insert(0, "team/audit/out")
import harness as H
from illiq_factor_60 import register
print(register(H))
print(sorted([k for k in H.FACTORS if "illiq" in k or k.startswith("oc_")]))
b = H.bundle()
import numpy as np
fac = H._fac_matrix(b, "illiq_down_60", {})
base = H._fac_matrix(b, "amihud_60", {})
ocf = H._fac_matrix(b, "oc_illiq_60", {})
print("shapes", fac.shape, base.shape, ocf.shape)
d = b.dates.get_loc("2026-01-05")
row_d = fac[d]; row_b = base[d]
m = (np.isfinite(row_d) & np.isfinite(row_b))
print("n finite both:", int(m.sum()))
if m.sum():
    print("frac down<=base:", float(((row_d[m] <= row_b[m] + 1e-9)).mean()))
    rr = row_d[m] / np.maximum(row_b[m], 1e-12)
    print("median down/base:", float(np.nanmedian(rr)))
print("oc finite:", int(np.isfinite(ocf[d]).sum()))
