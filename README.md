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
# Run the Audio Pipeline (Push-to-Talk + Whisper small.en, default)
uv run ostrich-audio

# Run the UI Agent (once implemented)
uv run python -m ui.agent.main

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

## Audio Module & STT Model

The audio input pipeline ([`src/audio/`](src/audio/main.py)) uses **Push-to-Talk (PTT)** (default key `KEY_F9`) with pre-warmed 16 kHz mono capture (`sounddevice`) and local Speech-to-Text via [`faster-whisper`](https://github.com/SYSTRAN/faster-whisper).

### Finalized STT Model: Whisper `small.en`

| Property | Value |
| --- | --- |
| Engine | `faster-whisper` (CTranslate2) |
| Model | `small.en` (English-only, 244M parameters) |
| Hugging Face Repo | [`Systran/faster-whisper-small.en`](https://huggingface.co/Systran/faster-whisper-small.en) |
| Download Size | ~464 MB (`model.bin` ~462 MB, `tokenizer.json` ~2.1 MB, `vocabulary.txt` ~413 KB, `config.json` ~2.6 KB) |
| Default Runtime | `device="cpu"`, `compute_type="int8"`, `16 kHz` mono PCM |
| Cache Directory | `~/.cache/huggingface/hub/models--Systran--faster-whisper-small.en/` |

### Model Download

- **Automatic (recommended):** `faster-whisper` downloads `Systran/faster-whisper-small.en` automatically on first run. All subsequent runs work fully offline.
- **Manual pre-download (optional):**
  ```bash
  # Using the Hugging Face CLI included in the venv
  uv run hf download Systran/faster-whisper-small.en

  # Or directly via faster-whisper (also verifies model loading)
  uv run python -c "from faster_whisper import WhisperModel; WhisperModel('small.en', device='cpu', compute_type='int8')"
  ```

### System Dependencies & Permissions (Linux)

```bash
# Debian / Ubuntu
sudo apt install -y libportaudio2 portaudio19-dev pipewire-pulse

# Fedora
sudo dnf install -y portaudio portaudio-devel pipewire-pulseaudio
```

`ostrich-audio` auto-detects the best push-to-talk backend (`hyprland` → `sway` → `evdev` → `portal` → `gnome` → `terminal`). For zero-prompt hold-to-talk across any Wayland/X11 desktop via `evdev`, optionally add your user to the `input` group and re-login (see [`docs/Keybindings.md`](docs/Keybindings.md) for backend details):

```bash
sudo usermod -aG input "$USER"
```

### Running the Audio CLI

```bash
# Continuous push-to-talk transcription (uses small.en by default)
uv run ostrich-audio

# Single utterance capture and exit
uv run ostrich-audio --once

# Override STT model (e.g. faster CPU fallbacks: base.en, tiny.en)
uv run ostrich-audio --model base.en

# Override PTT backend or keybind
uv run ostrich-audio --backend portal --key KEY_RIGHTCTRL

# Run on CUDA GPU (if configured)
uv run ostrich-audio --device cuda
```

`pyproject.toml` exposes two audio entrypoints:
- `ostrich-audio` (`audio.main:main`) — runs the audio pipeline CLI (equivalent to `uv run python -m audio.main`).
- `ostrich-ptt` (`audio.ptt:cli_main`) — lightweight helper invoked by compositor/GNOME keybinds to send `start`/`stop`/`toggle` signals.

### Troubleshooting: Mic Clipping at 100% Input Volume

On some Linux laptops (e.g., `Realtek ALC256` with PipeWire, where `Base Volume` is `10%` / `-60.00 dB`), leaving the mic at `100%` (`0.00 dB`, **+60 dB** above base volume) severely clips the signal. In testing at `100%` volume, capture hit `rms=0.6959`, `peak=1.1826`, and **23.73% clipped samples**, causing Whisper to output empty strings (`""`), punctuation (`. . . .`), or hallucinate the `initial_prompt` (`"UI voice command, click, type, scroll, close, save."`).

Lower the input source volume to **~18–25%** if you see empty, garbled, or prompt-echoed transcriptions:

```bash
# Check current default mic volume
pactl get-source-volume @DEFAULT_SOURCE@

# Lower gain to prevent clipping (try 25%, or 18% if still clipping)
pactl set-source-volume @DEFAULT_SOURCE@ 25%

# Restore to 100% if needed
pactl set-source-volume @DEFAULT_SOURCE@ 100%
```

*(With mic volume lowered to `18%`, `small.en` with `beam_size=1` on CPU transcribed cleanly in `~1.2s` / `1211 ms` — outperforming `base.en` and `distil-small.en` on the same test clip.)*

---

## Documentation (`docs/`)

All design, planning, and progress tracking live in `docs/`:

- **[`docs/UIAgent.md`](docs/UIAgent.md)** — Architecture and design spec for the UI Automation Agent (`Locator`, `Executor`, `Verifier`, `UI(target)` facade, and agent loop).
- **[`docs/Audio.md`](docs/Audio.md)** — Audio capture, push-to-talk (PTT) triggering, and local STT design spec (owned by Kevin).
- **[`docs/Keybindings.md`](docs/Keybindings.md)** — Push-to-talk keybinding backends and post-install behavior across Linux/Wayland/GNOME.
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
