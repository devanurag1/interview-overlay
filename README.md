# ⚡ Interview Overlay — Live AI Edition

A **screen-capture-invisible** floating overlay for Windows that listens to your interview call, transcribes the interviewer's questions in real time, and shows AI-generated answers — invisible to Zoom/Google Meet screen sharing.

## Features

- 🛡 **100% invisible to screen sharing** — uses Windows `WDA_EXCLUDEFROMCAPTURE` API
- 🎙 **Live audio capture** — listens to your system speakers/headphones (WASAPI loopback)
- 🤖 **Auto AI answers** — powered by Google Gemini API
- 📚 **Offline Q&A library** — hand-curated answers for common interview topics
- 🎨 **Dark, elegant UI** — always on top, draggable, adjustable opacity

## Requirements

- Windows 10 Build 19041+ (May 2020 Update) or Windows 11
- Python 3.8+

## Installation

```bash
pip install SpeechRecognition pyaudiowpatch google-generativeai
```

## Setup

1. Get a free Gemini API key at: https://aistudio.google.com/app/apikey
2. Run the overlay:

```bash
python interview_overlay.py
```

3. Paste your API key when prompted on first launch.
4. Click **🔴 START LIVE AI** to begin listening.

## Controls

| Key / Button | Action |
|---|---|
| `Ctrl+L` | Toggle Live AI on/off |
| `Ctrl+H` / `Esc` | Hide / show overlay |
| `○` button | Cycle opacity (93% → 75% → 50% → 30%) |
| `×` button | Close |
| `←` / `→` arrows | Navigate Q&A library |

## How It Works

```
Zoom/Meet audio → WASAPI loopback capture → Google Speech Recognition
→ Gemini AI → Answer shown on overlay (invisible to screen share)
```

## ⚠️ Note

Never commit your Gemini API key to version control. Enter it via the prompt at runtime.
