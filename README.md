# editmetry

Show Claude a finished video. It watches every frame, works out how the editor edits, and keeps that as a style you can apply to your own recording. Show it a 10 to 15 second clip and it learns that one effect.

Status: under construction. Nothing here is ready to use yet.

## What it will do

1. **Learn an editor.** Give it one or more finished videos of an editor. Agents look at every frame, write down every cut, zoom, caption and effect with the frames that prove it, and turn what repeats into a style file and a rule book. More footage, better style.
2. **Learn an effect.** Give it a short clip. Agents take that one effect apart, re-draw it as code, compare the re-drawing with the clip frame by frame, and keep it only if it also works with other text, colors and footage.
3. **Keep a library.** Two shelves on your own disk: Editors and Effects. One local page shows what was learned and the frames it was learned from.
4. **Apply.** Pick an editor (and effects) for your own recording. An agent plans the edit from the rule book; the engine computes every frame and renders it: FFmpeg for picture and sound, HyperFrames for graphics.

## What it needs, said plainly

- The code is free and open source. There is no paid tier, key or account of ours.
- Learning and planning are done by Claude inside Claude Code, so you need your own Claude subscription, and watching every frame uses a real share of its limits (one minute of 30 fps video is 1,800 frames).
- It runs on your own computer. Videos you learn from never leave it and are never copied into a library record.
- Not every effect can be re-drawn. Text motion, wipes, zooms and layered depth can; cutting a person out of the background, custom 3D models or smoke cannot, and the library says so instead of pretending.

## License

MIT. See `LICENSE` and `THIRD_PARTY_NOTICES.md`.
