# editmetry

Measure how a reference video is edited, then cut your own talking footage in that editing language, and check the result with the same ruler.

Status: under construction. Nothing here is ready to use yet.

## What it will do

1. **Measure** a reference video: cuts, zooms, caption style, sound hits, speech rhythm.
2. Write a **style card** from those measurements.
3. **Plan** an edit of your raw talking footage against that card. An AI model picks words and moments; the engine computes every frame. A rule-based planner works without any model.
4. **Render** the edit: FFmpeg for picture and sound, HyperFrames for graphics.
5. **Check** the output with the same measurements and hard technical gates.
6. **Show** reference and output side by side on one local page.

It runs on your own computer. No paid service is needed.

## License

MIT. See `LICENSE` and `THIRD_PARTY_NOTICES.md`.
