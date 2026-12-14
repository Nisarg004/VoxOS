# Calibration: laya:convaiinnovations/laya-multilingual

- Labelled decisions: 228 ({'outcome': 228}; data: {'bench': 228})
- Split by command: fit 137, **test 91** decisions (18 commands nothing was fitted or chosen on)
- Method chosen by 5-fold cross-validation over commands (pooled out-of-fold ECE): none 0.2196, temperature 0.1997, binning 0.2192 → **temperature** (T = 2.5383)

| Test metric | Uncalibrated | temperature | |
|---|---|---|---|
| ECE (15 bins) | 0.1953 | 0.1953 | same |
| Brier (top-1) | 0.2429 | 0.2509 | worse |
| ECE change, 95 % bootstrap over test commands | | -0.1360 to +0.1183 | includes 0 |
| Accuracy (top-1) | 0.5824 | 0.5824 | never changed by recalibration |
| Mean confidence | 0.7607 | 0.4769 | |

Every method on the test slice (for the record; the choice was made by cross-validation):

| Method | ECE | Brier (top-1) | NLL of the right option |
|---|---|---|---|
| none | 0.1953 | 0.2429 | 1.8080 |
| temperature | 0.1953 | 0.2509 | 1.4946 |
| binning | 0.0872 | 0.2211 | 1.8080 |

## Reliability curve (test)

| Confidence bin | n before | conf → acc before | n after | conf → acc after |
|---|---|---|---|---|
| 0.0 to 0.1 | 0 | — | 0 | — |
| 0.1 to 0.2 | 0 | — | 18 | 0.16 → 0.28 |
| 0.2 to 0.3 | 7 | 0.26 → 0.14 | 13 | 0.25 → 0.62 |
| 0.3 to 0.4 | 8 | 0.35 → 0.38 | 11 | 0.34 → 0.64 |
| 0.4 to 0.5 | 4 | 0.43 → 0.00 | 10 | 0.47 → 0.40 |
| 0.5 to 0.6 | 6 | 0.54 → 0.67 | 12 | 0.54 → 0.75 |
| 0.6 to 0.7 | 8 | 0.67 → 0.62 | 6 | 0.64 → 0.83 |
| 0.7 to 0.8 | 4 | 0.74 → 0.25 | 4 | 0.71 → 0.50 |
| 0.8 to 0.9 | 12 | 0.87 → 0.67 | 4 | 0.85 → 0.75 |
| 0.9 to 1.0 | 42 | 0.97 → 0.74 | 13 | 0.94 → 0.77 |

## §5.4 thresholds against the curve (reported, not changed)

| Threshold | p ≥ | share above, before | accuracy above, before | share above, after | accuracy above, after |
|---|---|---|---|---|---|
| act_direct_p | 0.9 | 0.462 | 0.738 | 0.143 | 0.769 |
| act_verified_p | 0.75 | 0.604 | 0.709 | 0.187 | 0.765 |
