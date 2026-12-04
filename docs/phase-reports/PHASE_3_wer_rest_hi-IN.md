# STT WER report — Sarvam saaras:v4 (REST, language hi-IN, mode codemix)

- **fixtures:** synthetic:sarvam-tts (SYNTHETIC speech: overstates real-world accuracy)
- **generated:** 2026-12-04T11:21:00
- WER after romanizing both sides; folded WER also merges romanization variants (see audio.py).

| Group | n | WER | WER (folded) | CER | exact | latency p50 / p95 ms |
|---|---|---|---|---|---|---|
| all | 360 | 0.224 | 0.190 | 0.124 | 0.51 | 234.0 / 516.5 |
| en-IN | 120 | 0.167 | 0.163 | 0.065 | 0.62 | 243.1 / 531.7 |
| en-IN/office | 60 | 0.181 | 0.181 | 0.088 | 0.55 | 250.4 / 516.5 |
| en-IN/quiet | 60 | 0.153 | 0.146 | 0.042 | 0.68 | 234.0 / 621.6 |
| hi-IN | 120 | 0.338 | 0.289 | 0.211 | 0.29 | 224.4 / 721.0 |
| hi-IN/office | 60 | 0.364 | 0.316 | 0.261 | 0.25 | 240.1 / 808.6 |
| hi-IN/quiet | 60 | 0.311 | 0.263 | 0.160 | 0.33 | 213.2 / 394.0 |
| mixed | 120 | 0.190 | 0.136 | 0.097 | 0.63 | 236.5 / 432.6 |
| mixed/office | 60 | 0.204 | 0.150 | 0.119 | 0.62 | 237.8 / 610.5 |
| mixed/quiet | 60 | 0.176 | 0.122 | 0.075 | 0.65 | 236.5 / 378.3 |
| office | 180 | 0.241 | 0.209 | 0.156 | 0.47 | 241.6 / 587.9 |
| quiet | 180 | 0.206 | 0.171 | 0.093 | 0.56 | 227.3 / 417.1 |

## Worst 12

| id | reference | hypothesis | WER (folded) |
|---|---|---|---|
| hi-IN-14-priya-office | रुको | हाँ, लोग। | 2.00 |
| en-IN-18-priya-office | Stop | What name? | 2.00 |
| mixed-18-rahul-office | Nahi dusra wala | नहीं। दूसरी सूची खोलो। दूसरा वाला। | 1.67 |
| hi-IN-14-rahul-office | रुको | नहीं। | 1.00 |
| hi-IN-16-priya-office | हाँ कर दो | 1 second रुको। कर दो। | 1.00 |
| en-IN-12-shubh-quiet | Mark it as reviewed | Market has reviewed. | 0.75 |
| en-IN-12-priya-quiet | Mark it as reviewed | Market has reviewed. | 0.75 |
| en-IN-12-rahul-quiet | Mark it as reviewed | Market has reviewed. | 0.75 |
| hi-IN-02-priya-office | फाइलिंग की टेबल दिखाओ | category filing की table दिखाओ। | 0.75 |
| hi-IN-11-priya-office | फॉर्म सेव कर दो | alert दिखाओ, save कर दो। | 0.75 |
| en-IN-12-shubh-office | Mark it as reviewed | Market has reviewed. | 0.75 |
| en-IN-12-priya-office | Mark it as reviewed | Market has reviewed. | 0.75 |
