"""Joins the frames and captions of frontend/scripts/record-demo.mjs into docs/submission/wintergrid_demo.mp4 (no sound).

    pip install imageio-ffmpeg && python scripts/make_video.py RECORDING_DIR
"""
from __future__ import annotations

import html
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CARD = """import { chromium } from '@playwright/test'; import { readFileSync } from 'node:fs'
const b = await chromium.launch({ channel: 'chrome' }), p = await b.newPage({ viewport: { width: 1920, height: 108 } })
for (const { file, body } of JSON.parse(readFileSync(0, 'utf8'))) { await p.setContent(body); await p.screenshot({ path: file }) }
await b.close()"""


def stamp(ms: float) -> str:
    s, ms = divmod(int(ms), 1000)
    return f"{s // 3600:02}:{s // 60 % 60:02}:{s % 60:02},{ms:03}"


def track(path: Path, files: list[str], times: list[float], end: float) -> Path:
    rows = [f"file '{f}'\nduration {max(b - a, 1) / 1000:.3f}" for f, a, b in zip(files, times, [*times[1:], end])]
    path.write_text("\n".join(rows) + f"\nfile '{files[-1]}'\n")
    return path


def main(rec: Path) -> None:
    import imageio_ffmpeg
    t = json.loads((rec / "timeline.json").read_text())
    caps, frames, end = t["captions"], t["frames"], t["end"]
    style = "margin:0;height:108px;display:grid;place-items:center;background:#1b2a41;color:#fff;font:600 29px/1.3 -apple-system,Helvetica,sans-serif;text-align:center;padding:0 70px;box-sizing:border-box;text-wrap:balance"
    cards = [{"file": str(rec / f"cap{i:02}.png"), "body": f'<body style="{style}">{html.escape(c["text"])}</body>'} for i, c in enumerate(caps)]
    subprocess.run(["node", "--input-type=module", "-e", CARD], cwd=ROOT / "frontend", input=json.dumps(cards), text=True, check=True)
    a = track(rec / "frames.txt", [f"{rec}/frames/{f['f']}" for f in frames], [0, *[f["t"] for f in frames[1:]]], end)
    b = track(rec / "caps.txt", [c["file"] for c in cards], [0, *[c["t"] for c in caps[1:]]], end)
    out = ROOT / "docs/submission/wintergrid_demo.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(a), "-f", "concat", "-safe", "0", "-i", str(b), "-filter_complex",
                    "[0]fps=30,scale=1920:972:flags=lanczos:out_range=tv:out_color_matrix=bt709,setsar=1,format=yuv420p[v];[1]fps=30,scale=out_range=tv:out_color_matrix=bt709,setsar=1,format=yuv420p[c];[v][c]vstack[o]", "-map", "[o]", "-t", f"{end / 1000:.2f}",
                    "-c:v", "libx264", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-crf", "20", "-preset", "slow", "-movflags", "+faststart", str(out)], check=True)
    out.with_suffix(".srt").write_text("\n".join(f"{i}\n{stamp(c['t'])} --> {stamp(e)}\n{c['text']}\n" for i, (c, e) in enumerate(zip(caps, [*[c["t"] for c in caps[1:]], end]), 1)))
    print(f"{out.relative_to(ROOT)}: {end / 1000:.0f} s, {out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
