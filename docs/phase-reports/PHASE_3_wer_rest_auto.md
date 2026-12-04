# STT WER report — Sarvam saaras:v4 (REST)

- **fixtures:** synthetic:sarvam-tts (SYNTHETIC speech: overstates real-world accuracy)
- **generated:** 2026-12-04T11:14:14
- WER after romanizing both sides; folded WER also merges romanization variants (see audio.py).

| Group | n | WER | WER (folded) | CER | exact | latency p50 / p95 ms |
|---|---|---|---|---|---|---|
| all | 360 | 0.245 | 0.209 | 0.138 | 0.48 | 229.2 / 726.8 |
| en-IN | 120 | 0.203 | 0.196 | 0.096 | 0.56 | 240.2 / 821.7 |
| en-IN/office | 60 | 0.212 | 0.205 | 0.138 | 0.52 | 240.2 / 921.1 |
| en-IN/quiet | 60 | 0.194 | 0.188 | 0.053 | 0.60 | 244.6 / 447.4 |
| hi-IN | 120 | 0.353 | 0.305 | 0.217 | 0.28 | 236.2 / 743.6 |
| hi-IN/office | 60 | 0.386 | 0.338 | 0.256 | 0.25 | 223.8 / 460.2 |
| hi-IN/quiet | 60 | 0.320 | 0.272 | 0.177 | 0.32 | 255.9 / 803.3 |
| mixed | 120 | 0.199 | 0.143 | 0.102 | 0.61 | 222.5 / 482.6 |
| mixed/office | 60 | 0.211 | 0.154 | 0.123 | 0.60 | 227.8 / 598.1 |
| mixed/quiet | 60 | 0.186 | 0.133 | 0.082 | 0.62 | 217.5 / 382.2 |
| office | 180 | 0.262 | 0.225 | 0.172 | 0.46 | 227.8 / 840.2 |
| quiet | 180 | 0.228 | 0.193 | 0.104 | 0.51 | 232.6 / 523.4 |

## Worst 12

| id | reference | hypothesis | WER (folded) |
|---|---|---|---|
| hi-IN-14-priya-office | रुको | હા, લોકો. | 3.00 |
| hi-IN-14-rahul-office | रुको | નહીં. લોકો. | 3.00 |
| en-IN-18-priya-office | Stop | What name is | 3.00 |
| hi-IN-14-priya-quiet | रुको | લૂકો. | 2.00 |
| hi-IN-06-rahul-office | ऑटोसेव चालू करो | Auto save ચાલુ કરો. | 1.67 |
| mixed-18-rahul-office | Nahi dusra wala | नहीं। दूसरी सूची खोलो। दूसरा वाला। | 1.67 |
| hi-IN-16-priya-office | हाँ कर दो | 1 second रुको। कर दो। | 1.00 |
| en-IN-16-priya-office | Switch sync off | Such Singh Kaaf. | 1.00 |
| en-IN-18-rahul-office | Stop | Settings. | 1.00 |
| en-IN-12-shubh-quiet | Mark it as reviewed | Market has reviewed. | 0.75 |
| en-IN-12-priya-quiet | Mark it as reviewed | Market has reviewed. | 0.75 |
| en-IN-12-rahul-quiet | Mark it as reviewed | Market has reviewed. | 0.75 |
