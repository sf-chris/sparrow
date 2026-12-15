Sparrow includes components maintained by their respective authors. Their
licences and notices continue to apply; Sparrow does not claim ownership of them.

- FFmpeg 8.0.1 and x264 c24e06c: GPL-2.0-or-later, separate command-line
  executables. Exact source archives, licences and the build script are included
  under `sources` in the package; the release workflow keeps them with binaries.
  https://ffmpeg.org/ and https://code.videolan.org/videolan/x264
- dav1d 1.5.5: BSD-2-Clause, built into FFmpeg to decode AV1 video.
  https://code.videolan.org/videolan/dav1d
- pysubs2: MIT. https://github.com/tkarabela/pysubs2
- faster-whisper 1.2.1: MIT. https://github.com/SYSTRAN/faster-whisper
- Whisper base speech model: MIT, converted by SYSTRAN from the original Whisper model.
  Pinned model revision is in `sources.json`; source/model information:
  https://huggingface.co/Systran/faster-whisper-base
- WinSW 2.12.0: MIT. https://github.com/winsw/winsw/tree/v2.12.0
- Microsoft Visual C++ x64 Redistributable: Microsoft's runtime terms apply.
  The Windows installer includes the pinned Microsoft installer for the native
  speech-processing runtime. https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist
- HLS.js: BSD-2-Clause. https://github.com/video-dev/hls.js
- Sparrow's TV app (`/opt/sparrow/tv`, `android-tv/`): AndroidX Media3 1.9.4
  (Apache-2.0, https://github.com/androidx/media), ZXing core 3.5.3 (Apache-2.0,
  https://github.com/zxing/zxing) and the Archivo typeface (SIL Open Font
  Licence 1.1, its text in the app's `assets/fonts`).
- Transmission 3.00 (container image only): GPL-2.0-or-later or GPL-3.0, the
  Debian bookworm `transmission-daemon` package, run as a separate program when
  the owner asks Sparrow to set up downloads. Its copyright notice is at
  `/usr/share/doc/transmission-daemon/copyright`; Debian publishes the source.
  https://transmissionbt.com/
- Sparrow Node media tools (`/opt/sparrow/node-tools`, one archive per Linux
  architecture, downloaded by paired computers): FFmpeg, x264 and dav1d as above,
  built statically from the same pinned sources; Transmission 4 and the
  libraries it loads (musl, OpenSSL, curl, libevent and others, each under its
  own licence) unchanged from the signed Alpine Linux packages listed in each
  archive's `transmission/packages.txt`. Each archive carries the FFmpeg, x264,
  dav1d and zlib licences under `licences`. Alpine publishes every package's source
  and licence: https://gitlab.alpinelinux.org/alpine/aports and
  https://pkgs.alpinelinux.org

Python wheel metadata includes licences for the bundled Python dependencies.
`collect_licenses.py` copies their notices into each packaged distribution.
These are bundled libraries and programs; the owner does not run a separate
subtitle application. OpenSubtitles, TMDB and the configured reasoning provider
remain optional network integrations with their own account terms.
