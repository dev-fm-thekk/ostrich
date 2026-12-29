# Agent experiments

<!-- begin wikipedia -->
## Experiment 1: website (en.wikipedia.org)

Run: 2026-12-26 18:43

- Target: Chrome, temporary profile, visible window
- Guard: log in, create account, donate, edit, publish, save and upload are blocked
- One attempt per instruction, run in order on the same tab

| # | Instruction | Expected | Element chosen | Confidence | Action | Agent's verifier | Actual | Time (s) |
|---|---|---|---|---|---|---|---|---|
| 1 | switch to the dark colour theme | page turns dark | link (no name) | 0.34 | click | FAIL (nothing visible changed) | FAIL | 46.6 |
| 2 | type "Ostrich" in the search box | box contains Ostrich | nothing | - | - | FAIL (nothing on screen can be typed into) | FAIL | 1.1 |
| 3 | press the search button | Ostrich article opens | link "Search" | 0.99 | click | PASS | FAIL | 10.6 |
| 4 | show me who changed this article before | history page opens | link "Full article" | 0.33 | click | PASS | FAIL | 25.9 |
| 5 | go to the discussion page | Talk page opens | link (no name) | 0.44 | click | PASS | FAIL | 32.7 |
| 6 | take me back to the front page | Main Page opens | link "Main Page" | 0.35 | click | FAIL (nothing visible changed) | PASS | 9.6 |

**Actual passes: 1/6. Agent's verifier agreed with the actual result: 2/6.**
<!-- end wikipedia -->

<!-- begin settings -->
## Experiment 2: desktop app (GNOME Settings)

Run: 2026-12-26 18:45

- Target: GNOME Settings 46.7 through AT-SPI
- Guard: only the Search, Main Menu and Close buttons and search typing are allowed
- One attempt per instruction, run in order on the same window

| # | Instruction | Expected | Element chosen | Confidence | Action | Agent's verifier | Actual | Time (s) |
|---|---|---|---|---|---|---|---|---|
| 1 | open Settings | Settings window is active | (app launcher) | - | open | PASS | PASS | 11.9 |
| 2 | click the search button | a search box appears | button "Search" | 1.00 | click | PASS | PASS | 33.8 |
| 3 | type "about" in the search box | box contains about | textbox (no name) | 1.00 | type | PASS | PASS | 13.6 |
| 4 | open the About page | device details are shown | textbox (no name) containing "about" | 0.59 | click | FAIL (action failed: blocked) | BLOCKED | 4.9 |
| 5 | go to the Appearance settings | style choices are shown | textbox (no name) containing "about" | 0.25 | click | FAIL (action failed: blocked) | BLOCKED | 5.2 |
| 6 | open the main menu | menu entries appear | button "Main Menu" | 1.00 | click | PASS | PASS | 12.2 |
| 7 | close the window | Settings is no longer active | button "Close" | 0.99 | click | PASS | PASS | 8.6 |

**Actual passes: 5/7. Agent's verifier agreed with the actual result: 7/7.**
<!-- end settings -->

<!-- begin wikipedia-headless -->
## Experiment 1: website (en.wikipedia.org), wide layout

Run: 2026-12-26 18:50

- Target: Chrome, temporary profile, headless
- Guard: log in, create account, donate, edit, publish, save and upload are blocked
- One attempt per instruction, run in order on the same tab

| # | Instruction | Expected | Element chosen | Confidence | Action | Agent's verifier | Actual | Time (s) |
|---|---|---|---|---|---|---|---|---|
| 1 | switch to the dark colour theme | page turns dark | link (no name) | 0.41 | click | FAIL (nothing visible changed) | FAIL | 47.8 |
| 2 | type "Ostrich" in the search box | box contains Ostrich | textbox "Search Wikipedia" | 1.00 | type | PASS | PASS | 13.5 |
| 3 | press the search button | Ostrich article opens | button "Search" | 1.00 | click | PASS | PASS | 18.8 |
| 4 | show me who changed this article before | history page opens | listitem "Article" | 0.69 | click | PASS | FAIL | 21.4 |
| 5 | go to the discussion page | Talk page opens | link (no name) | 0.59 | click | PASS | FAIL | 16.8 |
| 6 | take me back to the front page | Main Page opens | link "Main Page" | 0.33 | click | FAIL (nothing visible changed) | PASS | 15.1 |

**Actual passes: 3/6. Agent's verifier agreed with the actual result: 3/6.**
<!-- end wikipedia-headless -->

## Observations

Written by hand; the scripts leave this section in place.

### Before and after the shortlisting and intent fix

| Experiment | Before | After |
|---|---|---|
| Wikipedia, visible window (925 px wide) | 0/6 | 1/6 |
| Wikipedia, wide layout (headless, 1280 px) | not run | 3/6 |
| GNOME Settings | 4/7 | 5/7 |

- The one Wikipedia pass gained in the visible window, and one of the three in the wide layout,
  is "take me back to the front page". The agent had not left the front page, so it proves nothing.
- Settings: typing in the search box now works, because only text fields are offered.
- Wide layout: typing and searching now work.

### Still failing

1. **The narrow layout hides controls.** At 925 px Wikipedia shows no search box and no "Dark"
   option until a menu or link is opened, and the agent does not plan such extra steps. An earlier
   version of these notes blamed shortlisting for those two; that was wrong. They were not on screen.
2. **Different words for the same thing.** "discussion page" shares no word with "Talk", and
   "who changed this article" shares none with "View history". Word matching cannot bridge this.
3. **Controls without names.** A link with no name was chosen for two instructions.
4. **The agent still acts when unsure** (0.25 to 0.69 on wrong elements).
5. **The verifier still passes wrong clicks** whenever something on screen changes.
6. **Settings sidebar entries expose no action**, so "About" and "Appearance" cannot be chosen.
7. **Limits of this test.** One run each, one attempt per instruction, on live pages.
