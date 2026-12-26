# Ostrich

Ostrich is a UI Automation Agent with voice/audio input, built around a target-agnostic backend (`linux` AT-SPI / `browser` Playwright) and an audio command pipeline.

---

## Setup & Running with `uv`

This project uses [`uv`](https://docs.astral.sh/uv/) for Python environment and dependency management.

```bash
# Install uv (if not already installed)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Create virtual environment and install dependencies
uv sync

# Start the local model (llama.cpp + Qwen) in one terminal
uv run model

# Start the agent in another
uv run agent

# Run tests
uv run pytest
```

### The local model

`uv run model` needs `llama-server` from [llama.cpp](https://github.com/ggml-org/llama.cpp/releases). Put it on your `PATH`, unpack the release into `~/.local/share/ostrich/llama.cpp/`, or set `OSTRICH_LLAMA_SERVER`. The default model is Qwen3.5-4B (Q4_K_M, about 2.7 GB), downloaded on the first run. On a machine with less memory, use the small one (much weaker):

```bash
OSTRICH_MODEL=unsloth/Qwen3.5-0.8B-GGUF:Q4_K_M uv run model
```

The agent also works without the model for simple commands (`uv run agent`, then `help`).

---

## Documentation (`docs/`)

All design, planning, and progress tracking live in `docs/`:

- **[`docs/UIAgent.md`](docs/UIAgent.md)** — Architecture and design spec for the UI Automation Agent (`Locator`, `Executor`, `Verifier`, `UI(target)` facade, and agent loop).
- **[`docs/Audio.md`](docs/Audio.md)** — Audio capture, VAD/triggering, and STT design spec (owned by Kevin).
- **[`docs/Sprint.html`](docs/Sprint.html)** — Interactive Sprint 1 board.
- **[`docs/Updates.md`](docs/Updates.md)** — Sprint/build progress log.

---

## Using `docs/Sprint.html`

`docs/Sprint.html` is an interactive sprint board that lets you check off stories and acceptance criteria, filter by assignee (`Abhiram` / `Kevin`), and track story-point progress.

To share your updates with the team via Git:
1. Open `docs/Sprint.html` in your browser and check off completed stories or acceptance criteria (auto-saved locally in `localStorage`).
2. Click **"Save for Git (Download HTML)"** to download `Sprint.html` with your current progress embedded.
3. Replace `docs/Sprint.html` with the downloaded file, then `git commit` and `git push`.
4. When teammates `git pull` and open `docs/Sprint.html`, they will see your updated progress.

---

## Using `docs/Updates.md`

`docs/Updates.md` should be updated **after each sprint or build** to record:
- What was completed vs. what is still pending.
- Working product status (what runs end-to-end).
- How close we are to completing the sprint and overall project objectives (Dec 31, 2026 deadline).
