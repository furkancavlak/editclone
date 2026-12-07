# Third-party notices

EditClone's own code is MIT licensed (see `LICENSE`). It calls or depends on the software below. Nothing in this list is copied into the repository.

| Software | How it is used | License |
|---|---|---|
| FFmpeg | Called as an external program found on the user's system. Not bundled. | LGPL/GPL, depending on the user's build |
| HyperFrames 0.10.10 | npm dependency; renders the graphics layer | Apache-2.0 |
| faster-whisper, CTranslate2 | Python dependency; word timings | MIT |
| OpenCV | Python dependency; frame analysis | Apache-2.0 |
| PySceneDetect | Python dependency; cut detection | BSD-3-Clause |
| librosa | Python dependency; audio analysis | ISC |
| NumPy, SoundFile, jsonschema | Python dependencies | BSD-3-Clause, BSD-3-Clause, MIT |
| SciPy | Python dependency; resampling and the loudness filter of the voice chain | BSD-3-Clause |
| EasyOCR (+ PyTorch) | Optional extra `ocr`; the text gate (`editclone gates`). Not installed by default; without it the text gate reports SKIPPED. Its detector/recognizer weights are downloaded by the user, never by EditClone. | Apache-2.0 (PyTorch: BSD-3-Clause) |
| pyloudnorm | Optional extra `loudness`; when installed the voice chain measures BS.1770 loudness with it, otherwise with the same algorithm built in | MIT |
| DeepFilterNet (`deep-filter` program) | Optional external program for denoising in `editclone voice prepare`, found through `EDITCLONE_DEEPFILTER` or PATH. Not bundled; without it the voice is not denoised and the run says so. | MIT / Apache-2.0 |
| MODNet photographic portrait model | Default person matte, downloaded only by setup after exact size and SHA-256 verification; the ONNX file is the Apache-2.0 export published as `Xenova/modnet` on Hugging Face, pinned to one commit. A model NOTICE is copied beside the weight. | Apache-2.0 |
| ONNX Runtime | Runs the MODNet ONNX model locally. | MIT |
| MediaPipe Selfie Segmenter | Lightweight person-mask fallback, downloaded only by setup after exact size and SHA-256 verification. A model NOTICE is copied beside the weight. | Apache-2.0 |

Speech models are downloaded by the user under their own licenses. Reference videos, music, fonts and sound effects of other people are never part of this repository.

This table is checked against the installed packages before every release.
