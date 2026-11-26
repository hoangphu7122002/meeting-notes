"""README figure (AWS-diagram style).  python docs/assets/make_figures.py   (needs Google Chrome)
Facts: README.md (How it works, Architecture), app/ (Swift), pipeline/src/meeting_notes (prepare, diarize, transcribe, summarize, render)."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from awsfig import BLUE, GREY, INK, ORANGE, PURPLE, RED, TEAL, Fig  # noqa: E402

PY = "programming/language/python"
MODEL = "aws/ml/sagemaker-model"
STORE = "generic/storage/storage"

c = Fig(1600, 1010, HERE / "icons")
c.title("Meeting Notes: from a hotkey to notes.md, all on this Mac",
        "the app records; the Python pipeline runs after Stop; models are local (Core ML, MLX, Ollama)")

c.group(20, 110, 500, 470, "MeetingNotes.app (Swift / SwiftUI)", stroke=INK)
c.group(540, 110, 1160, 470, "Local models and services", stroke=TEAL, dash="7,5")
c.group(20, 520, 1580, 810, "Python pipeline (pipeline/, uv): runs after each recording or from the CLI", stroke=BLUE)

c.node(85, 235, "onprem/client/user", "You", ["⌃⌥⌘R or", "the pill"])
c.node(245, 235, "programming/language/swift", "Start recording", ["mic + system audio"], size=50)
c.node(420, 235, STORE, "Audio files", ["mic.m4a,", "system.m4a"], size=48)
c.arrow([(120, 235), (210, 235)])
c.step(165, 205, 1)
c.arrow([(280, 235), (385, 235)])
c.step(333, 205, 2)

c.node(640, 235, MODEL, "FluidAudio", ["Core ML pyannote", "community-1"], size=50)
c.node(860, 235, MODEL, "mlx-whisper", ["speech to text"], size=50)
c.node(1070, 235, MODEL, "Ollama", ["127.0.0.1:11434"], size=50)

xs = [140, 640, 860, 1070, 1280, 1480]
c.node(xs[0], 640, PY, "prepare", ["merge and normalise", "the audio"], size=48)
c.node(xs[1], 640, PY, "diarize", ["FluidAudio, else pyannote,", "else clustering"], size=48)
c.node(xs[2], 640, PY, "transcribe", ["mlx-whisper"], size=48)
c.node(xs[3], 640, PY, "summarize", ["local Ollama"], size=48)
c.node(xs[4], 640, PY, "render + finalize", ["notes.md, transcript.json"], size=48)
c.node(xs[5], 640, STORE, "~/MeetingNotes/", ["<date time> <title>/", "notes.md + audio"], size=48)
for a_, b_ in zip(xs, xs[1:]):
    c.arrow([(a_ + 40, 640), (b_ - 40, 640)])
c.step(390, 610, 4)
c.step(750, 610, 5)
c.step(965, 610, 6)
c.step(1175, 610, 7)
c.step(1380, 610, 8)

# audio -> prepare
c.arrow([(420, 345), (420, 490), (140, 490), (140, 600)])
c.plate(280, 486, "Stop: pipeline runs", 14)
c.step(450, 400, 3)
# stages call the local models
for x in (640, 860, 1070):
    c.arrow([(x, 345), (x, 605)], color=GREY, dash="7,5")

# Ollama down
c.arrow([(1070, 735), (1070, 785), (1480, 785), (1480, 735)], color=RED, dash="4,4")
c.plate(1275, 780, "Ollama down: notes.md without summary, rerun --from summarize", 14, color=RED)

c.legend_steps(40, 880, [
    "Hotkey or pill starts the recording",
    "The app records mic.m4a and system.m4a",
    "Stop: the pipeline runs",
    "prepare, then diarize (FluidAudio, else pyannote, else clustering)",
    "transcribe with mlx-whisper",
    "summarize with local Ollama",
    "render and finalize",
    "notes.md lands in ~/MeetingNotes/<date time> <title>/",
], cols=2, colw=700)
c.legend_arrows(1200, 880, [("flow", INK, ""), ("uses a local model", GREY, "7,5"), ("failure path", RED, "4,4")])
c.save(HERE / "how-it-works")
