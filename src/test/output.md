# Router and adapter test

Run: 2026-12-29 20:08

| Metric | Value |
|---|---|
| Prompts run | 17/17 |
| Passed (right side and verifier PASS) | 15/17 |
| Routed to the expected side | 17/17 |
| Adapter switches | 15 |
| Model load (s) | 45.0 |
| Total prompt time (s) | 202.9 |
| Mean per prompt (s) | 11.9 |
| Peak memory of the agent process, without Chrome (MB) | 2286 |

## Results

| # | Tests | Prompt | Expected | Routed (source, p) | Element | Verifier | Result |
|---|---|---|---|---|---|---|---|
| 1 | open site | open en.wikipedia.org | browser | browser (laya, browser 0.95) | - | PASS: snapshot changed | PASS |
| 2 | open app | open Settings | desktop | desktop (laya, desktop 0.68) | - | PASS: the app's window is active | PASS |
| 3 | type | type "Ostrich" in the Wikipedia search box | browser | browser (laya, browser 0.52) | textbox "Search Wikipedia" | PASS: element found, value matches | PASS |
| 4 | click | click the search button in Settings | desktop | desktop (laya, desktop 0.89) | button "Search" | PASS: snapshot changed | PASS |
| 5 | click | click the search button on Wikipedia | browser | browser (laya, browser 0.74) | button "Search" | PASS: snapshot changed | PASS |
| 6 | open app | open Calculator | desktop | desktop (laya, desktop 0.82) | - | PASS: the app's window is active | PASS |
| 7 | scroll | scroll down on Wikipedia | browser | browser (laya, browser 0.75) | - | PASS: snapshot changed | PASS |
| 8 | click | click the 7 button in Calculator | desktop | desktop (laya, desktop 0.97) | button "7" | PASS: snapshot changed | PASS |
| 9 | click | click the View history link on Wikipedia | browser | browser (laya, browser 0.85) | link "View history" | PASS: snapshot changed | PASS |
| 10 | scroll | scroll down in Settings | desktop | desktop (laya, desktop 0.91) | - | PASS: snapshot changed | PASS |
| 11 | scroll | scroll to the bottom on Wikipedia | browser | browser (laya, browser 0.90) | - | PASS: snapshot changed | PASS |
| 12 | window switch | switch to Settings | desktop | desktop (window) | - | PASS: window focus and position confirmed | PASS |
| 13 | scroll | scroll to the top on Wikipedia | browser | browser (laya, browser 0.85) | - | PASS: snapshot changed | PASS |
| 14 | screen split | split Settings and Chrome | desktop | desktop (window) | - | PASS: window focus and position confirmed | PASS |
| 15 | click | click the Talk link on Wikipedia | browser | browser (laya, browser 0.80) | link "Talk" | FAIL: nothing visible changed | FAIL |
| 16 | window switch | switch to Calculator | desktop | desktop (window) | - | PASS: window focus and position confirmed | PASS |
| 17 | unclear target | scroll down | desktop | desktop (current) | - | FAIL: snapshot did not change | FAIL |

## Processing time per step (s)

`-` means the prompt did not use that step. Scroll, open and window commands skip locate. `switch` includes starting the browser the first time.

| # | route | switch | observe | focus | locate | execute | verify | total |
|---|---|---|---|---|---|---|---|---|
| 1 | 6.01 | 16.28 | 0.18 | - | - | 1.93 | 2.73 | 27.14 |
| 2 | 19.52 | 0.00 | - | - | - | 5.97 | 0.10 | 25.59 |
| 3 | 6.24 | 0.07 | - | - | 7.88 | 0.57 | 7.26 | 22.02 |
| 4 | 2.74 | 0.03 | - | 0.32 | 4.52 | 0.01 | 7.42 | 15.04 |
| 5 | 2.58 | 0.07 | - | - | 4.85 | 0.53 | 8.89 | 16.93 |
| 6 | 2.30 | 0.00 | - | - | - | 5.10 | 0.10 | 7.50 |
| 7 | 5.48 | 0.11 | 1.89 | - | - | 0.30 | 2.23 | 10.01 |
| 8 | 2.00 | 0.03 | - | 0.29 | 3.68 | 0.01 | 5.45 | 11.45 |
| 9 | 2.13 | 0.07 | - | - | 3.98 | 0.54 | 7.56 | 14.28 |
| 10 | 1.78 | 0.03 | 2.94 | - | - | 1.26 | 3.02 | 9.04 |
| 11 | 2.21 | 0.08 | 1.83 | - | - | 0.24 | 1.12 | 5.49 |
| 12 | 0.03 | 0.00 | - | - | - | 0.08 | 0.04 | 0.15 |
| 13 | 2.34 | 0.08 | 2.14 | - | - | 0.18 | 1.19 | 5.93 |
| 14 | 0.03 | 0.00 | - | - | - | 5.41 | 0.14 | 5.59 |
| 15 | 3.16 | 0.08 | - | - | 6.32 | 0.55 | 3.23 | 13.34 |
| 16 | 0.04 | 0.00 | - | - | - | 0.10 | 0.06 | 0.19 |
| 17 | 0.00 | 0.00 | 2.18 | - | - | 7.25 | 3.79 | 13.22 |
| mean | 3.44 | 0.99 | 1.86 | 0.30 | 5.20 | 1.77 | 3.20 | 11.94 |
