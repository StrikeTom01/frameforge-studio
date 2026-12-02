"""Create synthetic offline fixtures; never read application data or historical media."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile

import imageio_ffmpeg
from PIL import Image


def generate(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    # Stage both files before replacing only these two fixture names.
    with tempfile.TemporaryDirectory(prefix="synthetic-media-", dir=output) as scratch:
        stage = Path(scratch)
        Image.new("RGB", (320, 320), (75, 112, 156)).save(
            stage / "offline-image.png", format="PNG", compress_level=9
        )
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-f", "lavfi", "-i", "testsrc=size=320x180:rate=12:duration=1",
                "-an", "-c:v", "libx264", "-threads", "1",
                "-pix_fmt", "yuv420p", "-map_metadata", "-1",
                "-fflags", "+bitexact", "-flags:v", "+bitexact",
                "-movflags", "+faststart", str(stage / "offline-clip.mp4"),
            ],
            check=True,
            timeout=45,
        )
        for name in ("offline-image.png", "offline-clip.mp4"):
            os.replace(stage / name, output / name)
    print("Generated synthetic production fixtures: video 320x180, image 320x320.")


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
