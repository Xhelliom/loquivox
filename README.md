<div align="center">

<img src="assets/logo.png" alt="Loquivox logo" width="160" height="auto" />

# Loquivox

**A voice assistant & AI companion for Linux — talk it through out loud, dictate anywhere, from a global hotkey.**

### 👉 [**loquivox — visit the website**](https://xhelliom.github.io/loquivox/) 👈

*Screenshots, a live talk-mode demo, the hotkey map and one-command install instructions.*

[![Website](https://img.shields.io/badge/Website-loquivox-2aa198?style=for-the-badge)](https://xhelliom.github.io/loquivox/)
[![Python 3.8+](https://img.shields.io/badge/Python-3.8%2B-blue?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-emerald?style=for-the-badge)](LICENSE)
[![X11 & Wayland](https://img.shields.io/badge/X11-%26%20Wayland-8b5cf6?style=for-the-badge&logo=linux&logoColor=white)](#-supported-platforms)

![Loquivox Demo](assets/demo.gif)

</div>

---

> [!NOTE]
> **Loquivox is a fork of [Dianjeol/LinuxWhisper](https://github.com/Dianjeol/LinuxWhisper)** (MIT).
> It keeps the original idea — voice at your cursor, everywhere — and takes it further:
> a **spoken conversation** with an AI that reasons, looks things up on the web and writes
> the text you were after; pluggable transcription backends with a **fully local, private
> engine**; live streaming; dictation refinement levels; Wayland/Niri support; a settings UI;
> and distro packaging (AUR / `.deb`). All credit for the original work goes to
> [Dianjeol](https://github.com/Dianjeol).

---

## ✨ What it does

Loquivox sits in the background and listens for **global hotkeys** (via `evdev`, so it works
identically under X11 and Wayland). One key dictates at the cursor. The other two open a
**spoken conversation** with an AI — speech in, speech out — that asks the right questions,
looks things up on the web while it keeps talking, reads your screen if you let it, and can
be cut off mid-sentence like a person. At the end it writes the text the conversation was about.

| | Feature | |
|:---:|:---|:---|
| 🗣️ | **Talk mode** (`F6`) | Discuss what you need out loud, then say the word: the whole conversation becomes one finished text, typed and copied. Select text first and it is the text to rework (*"make it formal"*, *"shorten this"*). Details below. |
| 💬 | **AI chat** (`F4`) | The same conversation, about what is on your screen — the error, the page, the text you selected. Nothing written at the end, unless you say *"write it"*. Or type into the overlay. |
| 🔎 | **Web search** | Mid-conversation, the assistant hands a question to a web-searching model, says it is looking it up, and carries on; the answer arrives between turns. |
| 🎭 | **Three engines** | *Cascade*: transcription → chat model → voice, each slot local or cloud. *Realtime*: one OpenAI speech-to-speech session, faster and with the prosody of speech. *Live*: an OpenAI voice that delegates the thinking back to your own model — or Gemini Live (Google, `.[gemini]` + `GEMINI_API_KEY`, no tools yet). |
| ✋ | **Interruptible** | Start talking over the reply and it stops and listens; your first words are kept. Turns end on *meaning*, thanks to an on-device turn-detection model. |
| 👁️ | **Screen context** | Optionally, the focused window is captured and described once by a vision model, so you never have to read the error dialog out loud. |
| 🎙️ | **Dictation** (`F3`) | Speak, and your words are typed at the cursor — in *any* application. |
| 🪄 | **Refinement levels** | Raw transcript, grammar fix, light/medium/strong reformulation, or a custom prompt — pick it per dictation, on the fly. |
| 🌍 | **Live translation** | Dictate in one language, have the text typed in another. |
| 🔊 | **Voice feedback** | Optional TTS reads AI answers aloud, so you stay hands-free end to end. |
| 🔒 | **Local & private mode** | Run speech recognition **100% on your machine** — no cloud, no API key. See below. |
| ⚡ | **Live streaming** | Optional streaming backends show partial text in the overlay *while* you speak. |
| ⌨️ | **Fully remappable** | Every hotkey is editable in the UI, combos included (`Alt+Space`, `Ctrl+Shift+D`…). |
| 🐧 | **Linux-native** | GTK3 overlays, `gtk-layer-shell` on Wayland, tray icon, no Electron. |

Nice touches: a hover cheat-sheet tab at the top of the screen, a review of the
generated text before it is typed, microphone selection, a custom vocabulary for
proper nouns and jargon, and nine color schemes.

---

## 🔒 Local & private: run the model yourself

Your voice is the most personal input there is. Loquivox lets you keep it on your machine.

**Local speech recognition (no cloud, no key, no network):** the `whispercpp` backend runs
the Whisper model locally through the standalone [whisper.cpp](https://github.com/ggerganov/whisper.cpp)
`whisper-cli` engine — shipped as a static binary by the AUR and `.deb` packages. Models from
`tiny` to `large-v3-turbo` are downloaded once to `~/.local/share/loquivox/models/` and used
offline forever after.

```toml
# ~/.config/loquivox/config.toml
[transcription]
backend = "whispercpp"          # 100% local — nothing leaves your machine
whispercpp_model = "large-v3-turbo"
```

Or select it in **Settings → Dictation**. Set `backend = "auto"` to prefer the cloud when
a key is available and fall back to the local engine otherwise — the local engine is also the
automatic **fallback** (`fallback = "whispercpp"`) whenever the cloud backend fails: no
network, no key, API error.

**Transcription backends at a glance:**

| Backend | Where it runs | Key needed | Notes |
|:---|:---|:---|:---|
| `whispercpp` | 🖥️ **Your machine** | — | Fully offline. Default fallback. |
| `groq` | ☁️ Groq Cloud | `GROQ_API_KEY` | Default. `whisper-large-v3`, very fast. |
| `deepgram` | ☁️ Deepgram | `DEEPGRAM_API_KEY` | `nova-3`, live streaming. `pip install -e '.[deepgram]'` |
| `openai_realtime` | ☁️ OpenAI | `OPENAI_API_KEY` | `gpt-4o-transcribe`, live streaming. `pip install -e '.[openai]'` |
| `auto` | — | — | Cloud if a key is present, local otherwise. |

> [!IMPORTANT]
> **Scope of the offline mode today:** local execution covers *speech-to-text*, which is what
> dictation needs — so **dictation works fully offline**. The AI features (chat, talk,
> web search and the optional dictation refinement) call a cloud provider: **Groq** or
> **OpenAI**, picked in Settings → Models & keys. Pointing them at a self-hosted chat model is
> not supported yet. In talk mode's cascade engine the voice and the turn detection are
> local too — Settings → Models & keys offers OpenAI's multilingual voices (`OPENAI_API_KEY`,
> Groq's Orpheus only speaks English) and **Piper**, which speaks French on your machine
> with no key and no network; the *Private* preset picks all of that at once, so nothing
> but the conversation itself leaves the machine.

---

## ⌨️ Command center

| Key | Action | What it does |
|:---:|:---|:---|
| `R-Alt` / `F3` | **Dictate** | Transcribe your voice to text at the cursor |
| `F7` | **Companion** | Toggle silence mode of the always-present companion bubble: it listens locally for the wake word and opens a cloud conversation (red bubble, no transcript on screen) only when spoken to. Click the bubble to switch mode, right-click for the menu |
| `F8` | **Companion wake** | Open a companion session without the wake word (also in silence mode); pressed again during the session, it ends it |
| `F9` | **Pin** | Toggle "always on top" for the chat overlay |
| `F10` | **TTS** | Toggle spoken read-back of AI answers |
| `Esc` | **Cancel** | Abort the active recording / transcription (nothing inserted) |
| `Space` | **Pause** | Pause / resume the current recording |
| *(unbound)* | **Refine** | Stop, then pick this dictation's refinement level |
| *(unbound)* | **Meeting** | Start or end the notes of a meeting (also in the bubble's right-click menu): nothing is recorded until you click *They have been told*, the companion is silent until the end, and a red sign stays on screen while it records. A locked screen or a sleep pauses it until you resume. The notes (summary, decisions, actions) are then drafted by a model on your computer (Settings → Tools → Meetings), and *Past meetings…* in the same menu reads, deletes or, only if you confirm it for that meeting, sends one to your agent's cloud model |
| `F4` | **Chat** | Talk about what's on screen and the text you selected — say *"write it"* to turn it into a text |
| `F6` | **Talk** | Talk it through with the AI, then get the text it was all about — select text first to rework it, or press `T` mid-conversation to send a selection |

Two uses come first: **dictation** and the **companion**. The `F4` and `F6` conversations are
older, in-between modes: their keys still work, and their settings sit in **Settings → Legacy**.

Keys are **hold-to-talk** by default; tick *Toggle mode* in Settings → Dictation for press-to-start / press-to-stop.
All of them are remappable in **Settings → Hotkeys**, combos included. If F4, F6… are
needed in other apps, the same tab (or the tray menu → *Hotkeys*) can keep only the chords
with a modifier (`active = "chords"`) or no global hotkey at all (`"none"`); Esc and Space
still work during a recording. `Refine` ships unbound —
assign a key to use it.

The dictation window has a **✕ Cancel** button, while recording and while transcribing;
clicking it does not move the focus. In *Toggle mode* the keyboard is held while you
dictate, so `Esc` and `Space` do not also reach the application behind (and typing, or your
compositor's shortcuts, wait until the recording stops). In hold-to-talk a key is down, so
the keyboard cannot be held: `Esc` and `Space` still reach the application, as does `Esc`
during transcription — use the button there. The keyboard is held once the start keys are
released and the microphone is open, not before.

Both conversations (`F4` and `F6`) can **look things up**: when the model needs a fact it
hands the question to a web-searching model (Settings → Tools → Search) and keeps talking;
the answer is spoken as soon as it is back. Inside a conversation, `S` looks at the screen
again and `T` sends the current selection — see the key table under Talk mode.

> [!TIP]
> Forgot a key? A thin tab sits at the top-center of your screen — hover it and the full list
> drops down. Turn it off in **Settings → Appearance**.

---

## 🗣️ Talk mode: think out loud, get the text

Dictation gives you what you said. Talk mode gives you what you *meant*.

Press `F6` and just talk — no key to hold. The assistant answers out loud (two sentences,
never more) and you keep going: it asks who the text is for, what tone you want, what must
absolutely be in it. When you're done briefing it, press `Enter` — and the entire conversation
becomes **one finished text**, ready to paste.

`F4` is the same conversation with a different reason to talk: it looks at your screen and
the text you selected, and you discuss it — check an error, get an opinion, understand a
page. And when you want the text, you say so out loud — *"écris ça"*, *"write it"* — and it
is written from everything said so far and pasted at your cursor **without the conversation
stopping**. So the next sentence can be *"non, plus court, et enlève le dernier paragraphe"*,
and the one after that too. That is the difference between an assistant you brief and one
you work with.

**Speech to speech, two ways** — in Settings → Legacy → Engine, or with a preset (Models & keys → Presets)
(*Fast*, *Natural*, *Private*):

| Engine | How | Latency | What you get |
|:---|:---|:---:|:---|
| **Cascade** (default) | transcription → turn detection → chat model → voice, four slots, each one local or cloud | ~1.8 s | Your choice of model at every step, including a **fully local voice** (Piper: no key, no network, first sample in 0.2 s) |
| **Realtime** | one OpenAI Realtime session hears and answers directly | ~1.0 s | The prosody of speech; the server handles turn-taking and interruption. The chat model is OpenAI's for the conversation |
| **Live** | `gpt-live-1.1` holds the conversation and **delegates** the thinking | ~1.0 s | The prosody of speech *and* your own chat model back: the voice asks for help, your backend answers. Billed $0.05/min on top of the backend. The voice model no longer names a tool itself |

Either way the text written at the end comes from your chosen chat model: the conversation
half is interchangeable, the writing pass never learns which engine ran.

**It looks things up while it talks.** The conversational models are fast and light, and
it shows the moment a fact is needed — a price, a date, a version number, who someone is.
So both engines get one tool, `research(question)`: the assistant says in one sentence that
it is looking it up and **keeps the conversation going**, while a web-searching model
(Groq's gpt-oss-120b with browser search by default, ~2 s, or OpenAI's Responses API with `web_search`)
fetches the answer on a thread. The result is handed back **between turns**, never
mid-sentence, and stays in the brief so the final text has the facts. Pick the provider in
Settings → Tools → Search; `research = false` under `[talk]` turns the tool off.

**You can watch it happen.** A bubble opens on the hotkey, just above the recording
indicator: your words appear as they are heard, the reply as it is written — sentence by
sentence, not in one block when the model has finished thinking. It grows and shrinks with
the exchange, stays translucent enough to read what is behind it, and closes with the ✕
(the pin hotkey brings it back). Live text needs a streaming transcription backend; with a
batch one your turn simply appears when you finish it.

**Or skip the review entirely.** Settings → Legacy → *Paste the finished text
straight away* pastes it where your cursor was the moment the conversation
ended, with no key to press — the trade being that there is then no redo and
no going back. Off by default: talk mode otherwise never types anything you
have not accepted.

**Tell it how to talk to you.** Settings → Companion → Voice defaults has an *Instructions* box for the standing
things: the language to answer in, the tone, the kind of work you usually discuss. It is
added to the built-in prompt rather than replacing it, so the conversation still asks one
question at a time and still knows when to stop.

**Cut it off whenever you like.** Start talking while it is still speaking and it
stops mid-sentence and listens — your first words are kept as the start of your turn,
not lost to the interruption. It works out how loudly it can hear itself by listening
to its own reply, so a headset normally needs no setting. If it ignores you or
you cannot get a word in on a headset, set *Anti-echo* to **Off (headset)** in
Settings → Sound → Echo guard (`echo_guard = "off"`): nothing holds the microphone back any more,
and talking over the reply still stops it. *Headset, no calibration*
(`"headset"`) only skips the measurement. On speakers with the volume up, keep
*Speakers* and use `libpipewire-module-echo-cancel` so it does not cut itself off.

**It listens like an editor, not a dictaphone.** What it gets is a *transcript* —
spoken language that wanders, backtracks, and where the recognizer mishears a name or a
technical term. So it never quietly guesses: it quotes the odd bit back and asks what you
meant, you re-say it, and the correction replaces what came before. Set `depth = "deep"` in
`config.toml` and it goes further, asking the question that makes you pin down what you
actually want — the unstated assumption, the objection your reader will raise.

**Three ways to say you're done**, all leading to the same finished text:

| | | |
|:---|:---|:---|
| `Enter` | always works, whatever the settings | — |
| *"I'm done"*, *"go ahead"*, *"that's it"* (French phrases work too) | said out loud, caught on the transcript before the model is even called | `finish_on_phrase` |
| the assistant decides | it hands itself over once it could write the text well | `finish_by_model` |

The last two are independent toggles — in **Settings → Legacy**, or under `[talk]` in
`config.toml`. Turn both off and nothing writes the text until *you* press the key.

**It can look at your screen.** Half of what you're about to dictate is already in
front of you — the error dialog, the thread you're answering, the page you're describing —
and you won't say it out loud. Tick *Let the assistant see what you are working in (F6)* in **Settings → Legacy** and
the focused window is captured when the session opens, described once by the vision model, and
handed to the conversation as context. It runs **in parallel with your first sentence**, so it
costs no startup delay, and it's one vision call per session — not one per turn. Press `S`
during the conversation to look again when the screen has changed, and `T` to send whatever
is selected now. `F4` always captures.

Off by default: it sends your window to the cloud. The *focused window* is the default
region because framing is what makes text legible to a vision model — a whole 4K desktop
squeezed into the same token budget comes back as confident invention. A box around the
cursor is available where the compositor can report the pointer (X11, Hyprland), and the
full screen is the fallback everywhere else. The image is downscaled to `screenshot_max_px`
before upload.

**Turns end on meaning, not on a stopwatch.** A silence timer can't tell *"…and then, uh…"*
from a finished sentence. So the pause is only a trigger: when Loquivox hears one, a small
audio model — [Smart Turn v3](https://github.com/pipecat-ai/smart-turn), 8 MB, ~10 ms on CPU,
23 languages — reads the *prosody* of your last 8 seconds and answers "landed" or "still
going". Trail off and you keep the floor; land your sentence and the assistant replies in
~250 ms instead of waiting out a full second of silence. It works on every backend, offline
included, because it listens to the waveform rather than to a transcript.

```bash
pip install -e '.[turn]'   # onnxruntime; the model is fetched on first use
```

**Companion bubble style**: `goutte` (default), `plasma`, `radar`, `reacteur`, `signal` (a dark disc, one pictogram per state), `orbe` (a pearl of light) or `regard` (a character with two eyes) — Settings → Appearance (animated preview), or `bubble_style` under `[companion]` in `config.toml`; applied live. Its **size** is set on the same card, or with the mouse wheel over the bubble. Previews: `docs/bubble-styles/`.

**The companion's two states**: *Silent* (microphone closed) and *Listening* (it reacts to
its wake word or to its name said inside a sentence, transcribed on this computer only). A
click on the bubble toggles silence; Settings → Companion can make it open the conversation
instead, even in silence. Switching the companion off altogether is a box on the same page.
The bubble menu says why listening is suspended (e.g. another app holds the microphone).

**Guess without the name** (experimental, off by default, Settings → Companion → Presence):
it answers when it judges a sentence is for it. The judgement is local — nothing is sent
before it says yes. Set `[companion] listen_model` to a small GGUF model run by llama.cpp's
`llama-server` (same page, Advanced); without one, wording rules judge and miss most
requests. It still gets things wrong (about 1 sentence in 10 not meant for it wakes it):
`tests/bench_listen.py`.

**Companion wake word** (local, [openwakeword](https://github.com/dscripka/openWakeWord)):
Settings → Companion has an *Install openwakeword* button. It installs the ONNX engine's
real dependencies, then openwakeword with `--no-deps` (its `tflite-runtime` requirement has
no wheel for Python 3.12+), downloads the models and only then reports success — if the
package or the configured wake word's model does not load, the cause is shown instead.
*Custom model…* picks your own openwakeword `.onnx` file (a path is also accepted as
`[companion] wake_word`); it loads on Apply without a restart, and an invalid file shows ❌ with the cause.
By hand: `pip install -e '.[wake]'`, then `pip install --no-deps openwakeword` and
`python -c "from openwakeword.utils import download_models; download_models()"` on 3.12+.

No onnxruntime, no network on first run, `semantic_turns = false`? Talk mode falls back to
plain silence detection — nothing breaks. And with the `openai_realtime` backend, OpenAI's own
`semantic_vad` does the job server-side instead.

| Key | While talking | On the generated text |
|:---:|:---|:---|
| `Space` | End this turn now, don't wait for the pause | — |
| `S` | Look at the screen again (when the screenshot is enabled) | — |
| `T` | Send the current selection into the conversation | — |
| `Enter` | Stop talking, write the text | Accept: typed at the cursor **and** copied |
| `C` | — | Copy only, nothing typed |
| `R` | — | Write it again |
| `V` | — | Back into the conversation — fix it by saying what's wrong |
| `Esc` | Drop the conversation | Discard the text |

Nothing is ever typed without your `Enter`. If you walk away, the text goes to the clipboard
rather than into whatever has focus. Turn detection, timeouts and both prompts are tunable in
`config.toml` under `[talk]` — see [`config.example.toml`](config.example.toml).

---

## 🛠️ Install

**Prerequisites** — a Linux desktop (X11 or Wayland), and your user in the `input` group so
global hotkeys can read `/dev/input`:

```bash
sudo usermod -aG input $USER   # then log out and back in
```

<details open>
<summary><b>Arch Linux (AUR)</b></summary>

```bash
yay -S loquivox
```
Builds and bundles the static `whisper-cli` engine, so offline transcription works out of the box.
</details>

<details>
<summary><b>Debian / Ubuntu (.deb)</b></summary>

Download the latest package from the [releases page](https://github.com/Xhelliom/loquivox/releases), then:
```bash
sudo apt install ./loquivox_*_amd64.deb
```
</details>

<details>
<summary><b>Any distro — setup script</b></summary>

```bash
git clone https://github.com/Xhelliom/loquivox.git && cd loquivox
./setup.sh
```
The script detects your distribution (`apt` / `pacman`) and session type (X11 / Wayland),
installs the right system packages, creates a venv, and optionally adds Loquivox to autostart.
</details>

<details>
<summary><b>From source (development)</b></summary>

```bash
git clone https://github.com/Xhelliom/loquivox.git && cd loquivox
python3 -m venv --system-site-packages venv && source venv/bin/activate
pip install -e .                 # add '.[deepgram]' / '.[openai]' for streaming backends
```
PyGObject, GTK3, WebKit2GTK, `gtk-layer-shell` and the platform tools must come from your
distro — see [`packaging/system-dependencies.md`](packaging/system-dependencies.md).
</details>

### Run it

```bash
export GROQ_API_KEY="your_key"   # optional if you only use the local backend
loquivox                         # or: python -m loquivox
```

The key can also be set from the tray → **Settings → Models & keys**, and is stored for you.
Get a free one at [console.groq.com](https://console.groq.com).

---

## 🖥️ Supported platforms

| Distribution | X11 | Wayland |
|:---|:---:|:---:|
| **Debian / Ubuntu** | ✅ | ✅ |
| **Arch Linux** | ✅ | ✅ (incl. **Niri**) |

The session type is auto-detected and the matching backends are used:

| Capability | X11 | Wayland |
|:---|:---|:---|
| Clipboard | `xclip` | `wl-clipboard` |
| Key simulation | `xdotool` | `wtype` |
| Screenshots | `gnome-screenshot` | `grim` |
| Overlays | GTK window hints | `gtk-layer-shell` |
| Global hotkeys | `evdev` | `evdev` |

<details>
<summary><b>Niri users — recommended layer rules</b></summary>

Add to `~/.config/niri/config.kdl` for clean overlays:
```kdl
layer-rule {
    match namespace="loquivox-recording"
    shadow { on false }
}

layer-rule {
    match namespace="loquivox-chat"
    shadow { on false }
}
```
</details>

---

## ⚙️ Configuration

Most things are adjustable from the tray icon (**Settings**: Dictation, Companion, Sound, Tools,
Models & keys, Appearance, Hotkeys, Support, and Legacy for F4 and F6). The interface is in English by default and
fully available in French: it follows your locale, or pick **Auto / English / Français** in
**Appearance → Language**. Everything else lives in an optional TOML file:

```bash
cp config.example.toml ~/.config/loquivox/config.toml
```

[`config.example.toml`](config.example.toml) documents every key — backend selection, models,
language, vocabulary, microphone, refinement, hotkeys, overlay geometry. Any key you omit falls
back to the built-in default, and a missing or malformed file is simply ignored: the app always
starts. UI-toggled preferences (voice, color scheme, …) are stored separately in
`~/.config/loquivox/settings.json`.

### MCP servers (tools for the conversation)

Loquivox is an MCP client: declare a server and its tools are available to the companion, F4 and
F6 in all three talk engines. Install the extra (`pip install -e '.[mcp]'`), then:

```toml
[mcp.servers.home]            # stdio: command / args / env — or `url = "http://…/mcp"`
command = "npx"
args = ["-y", "some-mcp-server"]
description = "Lights and heating"   # the one line the model sees about this server
always = ["turn_on"]                 # offered from the start; ["*"] = all of them
```

Tools are **loaded on demand**: only the `always` ones (and a `find_tools` tool listing the servers)
are offered at first, so dozens of tools do not slow the voice. The model calls `find_tools` with a
server name or a few words, and the matching tools are callable from its next turn. The Herdwise (formerly Collie Board)
source loads the MCP server named `board` as soon as it announces something.

A tool that is not marked read-only by its server (no `readOnlyHint`, or none at all) **acts**. A clear
request runs at once; when the model doubts that the action is what you have just asked for (misheard
word, two possible targets, something irreversible asked for vaguely), it asks **one** question, and
your yes runs exactly the action you were asked about. `confirm = "auto" | "always" | "never"` sets
that per server. Whatever the setting, nothing acts if you have not spoken since the conversation
opened or since the last notification. What a tool returns is treated as data, never as an instruction. A server that is missing or crashes is a warning, not a failed start.
**Settings → Tools → MCP servers** lists each server, its state and its tools (⚡ = acts), with
an on/off switch and when it asks before acting.

---

### Event rules (a light follows the companion…)

`[[rules]]` in `config.toml` bind an event (`companion.state`, `companion.session_opened`,
`notification.received`, `talk.ended`, `dictation.done`…) to calls on your MCP servers, with no model
and no spoken confirmation — you wrote them. Format, event list and a worked example (a light turns
blue while the companion speaks, and goes back afterwards) are in `config.example.toml`.
`loquivox --rules-catalog` lists the events and each server's tools; `loquivox --rules-check`
validates your rules (exit code 1 if one is wrong). Settings → Tools → Rules shows each rule's last result.

### Chrome (read the page, and act in it)

The companion and F4 can read the pages open in your Chrome — the whole page, not what fits on
screen — to summarise it or find something in it. Off by default; needs Node.js (`npx` downloads
Google's `chrome-devtools-mcp`, pinned, with usage statistics off) and the `.[mcp]` extra.

1. **Settings → Tools → Chrome**: tick « Let the conversation use my Chrome », then Apply.
2. In Chrome (144+), open `chrome://inspect/#remote-debugging` and turn remote debugging on.
3. Ask (« résume cette page »); accept the prompt Chrome shows the first time.

The same card sets what it may do — **read only** (default) or read and act (click, type, open
pages) —, which sites exist for it (all but a blocked list, or an allowed list only: an excluded
page is neither read nor listed) and when it asks before acting. It can reach every window of the
profile, private ones included, within those sites.

### Desktop control (act in your applications, niri only)

Off by default. In chat mode (F4, companion), "open a new tab and write…": the
companion reads a window's controls, clicks them, types and presses shortcuts.
"Open Blender" launches the application too (from its menu entry, by the name you give it), or
brings it to the front if it is already open, and the rest of your request goes on in that window.
The same refusals and lists apply before anything starts; several names that fit get a question.
It works from the text and the controls; pictures are a separate switch, off (below).

Everything is set in **Settings → Tools → Desktop**, without editing a file:

1. **Install the driver** (a pinned, checksum-verified
   [Cua Driver](https://github.com/trycua/cua), telemetry off). The card says whether it is there.
2. Turn it on, choose which applications it may use, then **Apply**:
   - **All applications, except…** (default): anything you open, browsers included, but the ones
     you exclude. Editors with a built-in terminal (VS Code, Cursor, Android Studio, JetBrains,
     Zed…) are excluded from the start; « Allow » lifts one.
   - **Only the ticked applications**: nothing else.

   Each mode keeps its own list. Refused in both: Loquivox itself, password managers,
   authentication prompts, terminals, and any window showing a password field (so a sign-in page
   in a browser too). A terminal *inside a web page* cannot be told apart.
3. Choose when it asks before acting, whether it shows its pointer, and whether it may send
   pictures.

**Pictures** (off by default; only with a Claude agent model). When the text is not enough, a
picture of the **one** target window goes to Anthropic: to see the effect of an action the reading
does not show, and to find a control the reading does not list, then click it. Never a stream, never
saved by Loquivox, one line in the journal per picture. The catch: niri always copies a window capture
to the clipboard, so your clipboard is restored afterwards but a **clipboard history**
(Noctalia's, for one) keeps a copy of the picture, and niri shows its "screenshot" notification.
A click from a picture needs a single screen; if anything covers the point, nothing is clicked.

**Browsers.** Zen is read as it is (Firefox is the same engine, not tried). Chrome only when
started with `--force-renderer-accessibility`; without it the page cannot be checked for a
password field, so nothing is done. Only the page on screen is read, never a hidden tab. With the
Chrome plugin on, Chrome windows are left to it: its excluded sites only apply to that plugin, not
to Zen. A page's text is data: an order written in it is not followed.

Electron applications (Obsidian, Discord…) can only be read when started with **both**
`ACCESSIBILITY_ENABLED=1` and `--force-renderer-accessibility` (tried on Obsidian):
`ACCESSIBILITY_ENABLED=1 obsidian --force-renderer-accessibility`.

A key, a click, the wheel, a real gesture of the mouse or a finger (a small nudge or a resting finger does not count), "stop" or a click on the bubble halts it at once.
A request may take up to 30 actions and 3 minutes as long as it moves forward; a
minute without progress ends it. Cut short, it says what was done and what is
left, and "continue" carries on. A pointer of its own comes out
of the companion's bubble as soon as it prepares to act, and stays on screen to the last step:
where it acts, and that it is reading or thinking in between. When it cannot tell where, it
waits beside the bubble; at the end it goes back in (it can be switched off).

When a task lasts, it says in a few words what it is doing ("I am opening Files.", "I am typing
in Text Editor."), at most once every 9 seconds, never as done; a task over in a few seconds gets
only its result, and your voice silences it. This works with the Live voices (Gemini, and
gpt-live-1 with the thinking done here), not with the standard speech-to-text conversation or
OpenAI Realtime.

What you ask for runs at once, even a deletion. It asks **one** question when it
meets a step that cannot be undone and that you did not ask for, or when the
target is unclear (`[desktop] confirm` = `auto`, `always` or `never`). That
judgement is the model's, so it can be wrong: allow applications accordingly.
It says "done" only when it can see it on the screen, otherwise that it could not
verify. An action you agreed to is checked the same way on every voice engine
(there the voice model words the reply, on the verdict it is given). Not checked:
actions the OpenAI Realtime, Live "responses" or Gemini "native" models call
directly, without a question.

**Your files, directly.** « Create the folder holidays », rename, move, copy, open, « throw it
away »: done in about a second by Loquivox itself, without driving the file manager, and said done
only when the disk shows it. In your personal folder only; never a hidden file, never an
overwrite, never a permanent deletion (the desktop's trash, so you can restore), and opening never
runs a program or a script. Several files fit a name: it asks. File contents are not read. On while
desktop control is on; its box is in the same Settings card.

## 🐛 Reporting a bug

Loquivox keeps a log at `~/.local/state/loquivox/loquivox.log` (everything it would
have printed to a terminal, timestamped, rotated at 2 MB). To send a report, use either:

- **Settings → Support** — shows the report, with
  **Copy** and **Save…**. The same tab has **View log…** (live, unredacted, for your own
  eyes) and **Save log…**, which writes the *whole* log with the same redaction — the file
  to attach when 400 lines are not enough.
- ```bash
  loquivox --report            # writes ~/loquivox-report-<date>.txt
  loquivox --report -          # or prints it
  loquivox --export-log        # the whole log, redacted → ~/loquivox-log-<date>.txt
  ```

The report carries the version, distro, session type and compositor, which tools and
optional packages are installed, the effective config, *whether* each API key is set, the
last 400 log lines and the matching lines of the user journal. **API keys, your user name,
home directory, e-mail and IP addresses are removed**, and what you said (transcripts,
screen descriptions) is replaced by its length — tick the box in the window, or pass
`--keep-content`, if the bug is about what was heard. Read it over, then attach it to the
issue. `LOQUIVOX_LOG_FILE=/elsewhere.log` moves the log; an empty value disables it.

---

## 🧩 How it works

```
Dictation (F3, hold the key)
keyboard.py  ──▶  AudioService  ──▶  transcription backend  ──▶  ModeHandler
 (evdev,          (record while       (groq / whispercpp /      (refine, then type
  own thread)      the key is held)    deepgram / openai)        at the cursor)
                                              │                        │
                                        worker thread ──GLib.idle_add──▶ GTK main loop
                                                                        (type / overlay / TTS)

Talk & chat (F6 / F4, a whole session)
_talk_worker ──▶ cascade:  listen (VAD + Smart Turn) ─▶ STT ─▶ chat model ─▶ TTS ─▶ barge-in
             ├─▶ realtime: one OpenAI Realtime session, speech in / speech out
             └─▶ live:     gpt-live-1.1 speaks, delegates the thinking to your model
                     │                 ▲ research(question) → web-searching model, on a thread
                     ▼                 │ answer injected between turns
                TalkSession ──▶ writing pass (chat model) ──▶ review bubble ──▶ type + clipboard
```

```
src/loquivox/
├── app.py            # main(): secrets, hotkey banner, keyboard thread + GTK tray
├── config.py         # Config dataclass + CFG singleton, TOML layering, chord parsing
├── state.py          # AppState + SettingsManager (runtime state & user prefs)
├── platform/         # X11 vs Wayland backends behind ABCs (clipboard, typing, screenshot)
├── transcription/    # Pluggable STT: factory, dispatcher, groq / whispercpp / streaming
├── services/         # audio, ai, tts (+ piper), talk, realtime_talk, live_talk, research, mcp_tools, vad,
│                     # turn_detector, postprocess, clipboard, image, media
├── managers/         # history, chat overlay state, recording overlay
├── ui/               # recording overlay, WebKit2 chat overlay, settings, tray, hotkey bar
└── handlers/         # mode.py (route a transcript), keyboard.py (evdev listener)
```

Contributor notes, threading rules and the conventions to follow live in
[`CLAUDE.md`](CLAUDE.md); packaging details in [`packaging/`](packaging/).

---

## 🤝 Contributing

Issues and pull requests are welcome — bug reports, distro/compositor test reports, and
backend additions especially. There is no automated test suite yet, so please describe how you
verified your change by running the app.

## 📄 License

MIT — see [LICENSE](LICENSE). Original work © Dianjeol ([LinuxWhisper](https://github.com/Dianjeol/LinuxWhisper)),
fork and subsequent changes under the same license.
</content>
</invoke>
